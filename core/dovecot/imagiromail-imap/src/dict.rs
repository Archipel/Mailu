//! Dovecot dict proxy server (replaces podop). Serves the `quota` (quota_clone)
//! and `sieve` (default script) dicts from the admin API, as podop's UrlTable
//! did: lookup = GET <base><quote(key[/user])>, commit = POST JSON per key.
//!
//! Wire format, Dovecot 2.4 (protocol 4.x); 3.x hellos still work:
//!   H4\t0\t0\t\tsieve              hello: major minor value_type user dict
//!   L<key>\t<user>                 lookup  -> O<value> | N | F<error>
//!   B<tid>\t<user>  S<tid>\t<key>\t<value>  C<tid>  -> O<tid>
//!   R<tid>                         rollback, no reply
//! Keys are "priv/<path>" (per user) or "shared/<path>". Fields are tab-escaped.

use std::collections::HashMap;
use std::io::{self, BufRead, BufReader, Write};
use std::os::unix::net::{UnixListener, UnixStream};
use std::thread;

use crate::{admin, log};

pub const SOCKET: &str = "/tmp/imagiromail-dict.socket";

const KNOWN_DICTS: [&str; 2] = ["quota", "sieve"];

pub fn run(socket: &str) -> Result<(), String> {
    let admin_address = std::env::var("ADMIN_ADDRESS").map_err(|_| "ADMIN_ADDRESS is not set")?;
    let base = admin::base_url(&admin_address);
    let _ = std::fs::remove_file(socket);
    let listener = UnixListener::bind(socket).map_err(|e| format!("bind {socket}: {e}"))?;
    log!(Info, "dict proxy on {socket} -> {base}");
    let agent = admin::agent();
    for stream in listener.incoming() {
        match stream {
            Ok(stream) => {
                let conn = Conn::new(agent.clone(), base.clone());
                thread::spawn(move || {
                    if let Err(e) = conn.serve(stream) {
                        log!(Info, "dict connection ended: {e}");
                    }
                });
            }
            Err(e) => log!(Error, "dict accept: {e}"),
        }
    }
    Ok(())
}

struct Transaction {
    user: Option<String>,
    sets: Vec<(String, String)>,
}

struct Conn {
    agent: ureq::Agent,
    base: String,
    hello_user: Option<String>,
    transactions: HashMap<String, Transaction>,
}

impl Conn {
    fn new(agent: ureq::Agent, base: String) -> Self {
        Self { agent, base, hello_user: None, transactions: HashMap::new() }
    }

    fn serve(mut self, stream: UnixStream) -> io::Result<()> {
        let mut out = stream.try_clone()?;
        for line in BufReader::new(stream).split(b'\n') {
            let line = line?;
            let Some((&cmd, rest)) = line.split_first() else { continue };
            let rest = String::from_utf8_lossy(rest);
            let args: Vec<String> = rest.trim_end_matches('\r').split('\t').map(unescape).collect();
            log!(Debug, "dict <- {}{:?}", cmd as char, args);
            if let Some(reply) = self.handle(cmd, &args)? {
                log!(Debug, "dict -> {reply:?}");
                out.write_all(reply.as_bytes())?;
            }
        }
        Ok(())
    }

    /// Returns the reply line (with "\n"), None for no reply, Err to drop the connection.
    fn handle(&mut self, cmd: u8, args: &[String]) -> io::Result<Option<String>> {
        let arg = |i: usize| args.get(i).map(String::as_str).filter(|s| !s.is_empty());
        let bad = |what: &str| io::Error::new(io::ErrorKind::InvalidData, what.to_string());
        match cmd {
            b'H' => {
                let dict = arg(4).ok_or_else(|| bad("hello without dict name"))?;
                if !KNOWN_DICTS.contains(&dict) {
                    return Err(bad(&format!("unknown dict {dict:?}")));
                }
                self.hello_user = arg(3).map(str::to_owned);
                Ok(None)
            }
            b'L' => {
                let key = arg(0).ok_or_else(|| bad("lookup without key"))?;
                Ok(Some(self.lookup(key, arg(1))))
            }
            b'B' => {
                let tid = arg(0).ok_or_else(|| bad("begin without id"))?;
                let user = arg(1).map(str::to_owned);
                self.transactions.insert(tid.to_owned(), Transaction { user, sets: Vec::new() });
                Ok(None)
            }
            b'S' => {
                let (Some(tid), Some(key)) = (arg(0), arg(1)) else { return Err(bad("short set")) };
                let value = args.get(2).cloned().unwrap_or_default();
                self.transactions
                    .get_mut(tid)
                    .ok_or_else(|| bad("set in unknown transaction"))?
                    .sets
                    .push((key.to_owned(), value));
                Ok(None)
            }
            b'C' => {
                let tid = arg(0).ok_or_else(|| bad("commit without id"))?;
                let tx = self.transactions.remove(tid).ok_or_else(|| bad("commit of unknown transaction"))?;
                for (key, value) in &tx.sets {
                    self.store(key, value, tx.user.as_deref());
                }
                Ok(Some(format!("O{}\n", escape(tid))))
            }
            b'R' => {
                if let Some(tid) = arg(0) {
                    self.transactions.remove(tid);
                }
                Ok(None)
            }
            other => Err(bad(&format!("unsupported dict command {:?}", other as char))),
        }
    }

    /// "priv/quota/storage" + user -> <base>quota/storage/<user>
    fn url(&self, key: &str, user: Option<&str>) -> String {
        let (kind, path) = key.split_once('/').unwrap_or(("shared", key));
        let path = match (kind, user.or(self.hello_user.as_deref())) {
            ("priv", Some(user)) => format!("{path}/{user}"),
            _ => path.to_owned(),
        };
        format!("{}{}", self.base, admin::quote(&path))
    }

    fn lookup(&self, key: &str, user: Option<&str>) -> String {
        let url = self.url(key, user);
        let fetched = self.agent.get(&url).call().and_then(|mut resp| {
            let status = resp.status().as_u16();
            Ok((status, resp.body_mut().read_to_string()?))
        });
        match fetched {
            Ok((200, body)) => match serde_json::from_str::<serde_json::Value>(&body) {
                // Strings go out raw (sieve script text), anything else as JSON.
                Ok(serde_json::Value::String(s)) => format!("O{}\n", escape(&s)),
                Ok(value) => format!("O{}\n", escape(&value.to_string())),
                Err(e) => fail(&url, &format!("bad JSON: {e}")),
            },
            Ok((404, _)) => "N\n".to_owned(),
            Ok((status, _)) => fail(&url, &format!("HTTP {status}")),
            Err(e) => fail(&url, &e.to_string()),
        }
    }

    fn store(&self, key: &str, value: &str, user: Option<&str>) {
        let url = self.url(key, user);
        let value: serde_json::Value = match serde_json::from_str(value) {
            Ok(v) => v,
            Err(e) => return log!(Warning, "dict set {url}: value {value:?} is not JSON: {e}"),
        };
        match self.agent.post(&url).send_json(&value) {
            Ok(resp) if resp.status().is_success() => log!(Debug, "dict set {url} = {value}"),
            Ok(resp) => log!(Warning, "dict set {url}: HTTP {}", resp.status().as_u16()),
            Err(e) => log!(Warning, "dict set {url}: {e}"),
        }
    }
}

fn fail(url: &str, why: &str) -> String {
    log!(Error, "dict lookup {url}: {why}");
    format!("F{}\n", escape(&format!("admin lookup failed: {why}")))
}

/// Dovecot str_tabescape().
fn escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '\x01' => out.push_str("\x011"),
            '\0' => out.push_str("\x010"),
            '\t' => out.push_str("\x01t"),
            '\n' => out.push_str("\x01n"),
            '\r' => out.push_str("\x01r"),
            c => out.push(c),
        }
    }
    out
}

/// Dovecot str_tabunescape().
fn unescape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        if c != '\x01' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('1') => out.push('\x01'),
            Some('0') => out.push('\0'),
            Some('t') => out.push('\t'),
            Some('n') => out.push('\n'),
            Some('r') => out.push('\r'),
            Some(other) => out.push(other),
            None => {}
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn conn() -> Conn {
        Conn::new(admin::agent(), admin::base_url("10.0.0.1:80"))
    }

    #[test]
    fn tabescape_roundtrip() {
        let raw = "a\tb\nc\rd\x01e\0f";
        assert_eq!(escape(raw), "a\x01tb\x01nc\x01rd\x011e\x010f");
        assert_eq!(unescape(&escape(raw)), raw);
    }

    #[test]
    fn urls_follow_podop() {
        let mut c = conn();
        assert_eq!(
            c.url("priv/quota/storage", Some("a@x.be")),
            "http://10.0.0.1:80/internal/dovecot/quota/storage/a%40x.be"
        );
        assert_eq!(c.url("shared/sieve/name/default", Some("a@x.be")), "http://10.0.0.1:80/internal/dovecot/sieve/name/default");
        // protocol 3: user from the hello
        c.handle(b'H', &["3".into(), "0".into(), "0".into(), "b@x.be".into(), "sieve".into()]).unwrap();
        assert_eq!(c.url("priv/sieve/name/default", None), "http://10.0.0.1:80/internal/dovecot/sieve/name/default/b%40x.be");
    }

    #[test]
    fn transactions_and_errors() {
        let mut c = conn();
        assert!(c.handle(b'H', &["4".into(), "0".into(), "0".into(), "".into(), "nope".into()]).is_err());
        c.handle(b'B', &["7".into(), "a@x.be".into()]).unwrap();
        c.handle(b'R', &["7".into()]).unwrap();
        assert!(c.handle(b'C', &["7".into()]).is_err());
        assert!(c.handle(b'Z', &[]).is_err());
    }
}
