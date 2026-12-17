//! Per-user spam allowlist hook, called from the ham/spam imapsieve scripts with
//! the moved message on stdin:  allowlist add|remove <user> <admin address>
//! "add" (moved out of Junk) only records senders whose mail passed rspamd's
//! DMARC check (X-Mailu-DMARC), because default.sieve ignores the allowlist for
//! anything else. Failures are logged and swallowed: learning must never break
//! an IMAP move.

use std::io::Read;
use std::time::{SystemTime, UNIX_EPOCH};

use mailparse::{MailAddr, MailHeaderMap};

use crate::admin;

pub const KEY_FILE: &str = "/conf/allowlist.key";

pub fn run(args: &[String]) {
    if let Err(err) = post(args) {
        eprintln!("allowlist: {err}");
    }
}

fn post(args: &[String]) -> Result<(), String> {
    let [action, user, admin_address] = args else {
        return Err("usage: allowlist add|remove USER ADMIN_ADDRESS".into());
    };
    if action != "add" && action != "remove" {
        return Err(format!("unknown action {action:?}"));
    }
    // Read all of stdin so tee never sees a broken pipe.
    let mut message = Vec::new();
    std::io::stdin().read_to_end(&mut message).map_err(|e| format!("stdin: {e}"))?;
    let Some(sender) = sender(&message, action == "add")? else { return Ok(()) };

    let key = std::fs::read_to_string(KEY_FILE).map_err(|e| format!("{KEY_FILE}: {e}"))?;
    let ts = SystemTime::now().duration_since(UNIX_EPOCH).map_err(|e| e.to_string())?.as_secs().to_string();
    let sig = admin::hmac_hex(key.trim().as_bytes(), [action, user, &sender, &ts].map(String::as_str).join("\n").as_bytes());
    let url = format!("{}allowlist/{action}/{}", admin::base_url(admin_address), admin::quote(user));
    let resp = admin::agent()
        .post(&url)
        .header("X-Mailu-Timestamp", &ts)
        .header("X-Mailu-Signature", &sig)
        .send(sender.as_bytes())
        .map_err(|e| e.to_string())?;
    if !resp.status().is_success() {
        return Err(format!("HTTP {}", resp.status().as_u16()));
    }
    Ok(())
}

/// The single From address, lower-cased; None when there is nothing to learn.
fn sender(message: &[u8], need_dmarc_pass: bool) -> Result<Option<String>, String> {
    let (headers, _) = mailparse::parse_headers(message).map_err(|e| e.to_string())?;
    if need_dmarc_pass
        && !headers.get_first_value("X-Mailu-DMARC").is_some_and(|v| v.starts_with("pass "))
    {
        return Ok(None);
    }
    let mut senders = Vec::new();
    for from in headers.get_all_values("From") {
        let Ok(list) = mailparse::addrparse(&from) else { continue };
        for addr in list.iter() {
            match addr {
                MailAddr::Single(info) => senders.push(info.addr.clone()),
                MailAddr::Group(group) => senders.extend(group.addrs.iter().map(|i| i.addr.clone())),
            }
        }
    }
    senders.retain(|a| !a.is_empty());
    Ok(match senders.as_slice() {
        [one] => Some(one.to_lowercase()),
        _ => None,
    })
}

#[cfg(test)]
mod tests {
    use super::sender;

    #[test]
    fn picks_single_sender() {
        let msg = b"From: \"Bob B\" <Bob@Example.COM>\r\nX-Mailu-DMARC: pass example.com\r\n\r\nbody";
        assert_eq!(sender(msg, true).unwrap().as_deref(), Some("bob@example.com"));
        let no_dmarc = b"From: bob@example.com\n\nbody";
        assert_eq!(sender(no_dmarc, true).unwrap(), None);
        assert_eq!(sender(no_dmarc, false).unwrap().as_deref(), Some("bob@example.com"));
        let two = b"From: a@x.be, b@x.be\n\n";
        assert_eq!(sender(two, false).unwrap(), None);
    }
}
