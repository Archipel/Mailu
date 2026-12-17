//! Container start (replaces start.py): resolve the peer addresses, render the
//! Jinja templates in /conf, derive the allowlist key, start the dict proxy as
//! the mail user and exec dovecot in the foreground.

use std::collections::BTreeMap;
use std::fs;
use std::net::{IpAddr, ToSocketAddrs};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::process::CommandExt;
use std::path::Path;
use std::process::Command;
use std::thread::sleep;
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use crate::{admin, allowlist, log};

type Env = BTreeMap<String, String>;

pub fn run() -> Result<(), String> {
    let mut env: Env = std::env::vars().collect();
    for (name, default) in [("FRONT", "front"), ("ADMIN", "admin"), ("ANTISPAM_WEBUI", "antispam:11334")] {
        let address = host_address(&env, name, default)?;
        env.insert(format!("{name}_ADDRESS"), address);
    }

    let jinja = jinja_env();
    let bin = Path::new("/conf/bin");
    fs::create_dir_all(bin).map_err(|e| format!("{}: {e}", bin.display()))?;
    for entry in fs::read_dir("/conf").map_err(|e| format!("/conf: {e}"))? {
        let src = entry.map_err(|e| e.to_string())?.path();
        let (Some(stem), Some(ext)) = (src.file_stem(), src.extension()) else { continue };
        match ext.to_str() {
            Some("conf" | "lua") => render(&jinja, &env, &src, &Path::new("/etc/dovecot").join(src.file_name().unwrap()), None)?,
            Some("script") => render(&jinja, &env, &src, &bin.join(stem), Some(0o555))?,
            _ => {}
        }
    }

    // Key for the allowlist hook, derived from SECRET_KEY the same way the
    // admin (mailu/internal/views/dovecot.py) does, so SECRET_KEY itself is
    // never written to disk; readable by the mail user only.
    let secret = env.get("SECRET_KEY").ok_or("SECRET_KEY is not set")?;
    write(allowlist::KEY_FILE, &admin::hmac_hex(secret.as_bytes(), b"mailu-allowlist"), 0o400)?;

    let (uid, gid) = passwd_ids("mail")?;
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    Command::new(exe)
        .arg("dict")
        .env_clear()
        .envs(&env)
        .uid(uid)
        .gid(gid)
        .spawn()
        .map_err(|e| format!("start dict proxy: {e}"))?;

    run_ok(Command::new("chown").args(["mail:mail", "/mail"]))?;
    run_ok(Command::new("chown").args(["-R", "mail:mail", "/var/lib/dovecot", "/conf"]))?;

    let err = Command::new("/usr/sbin/dovecot")
        .args(["-c", "/etc/dovecot/dovecot.conf", "-F"])
        .env_clear()
        .envs(&env)
        .exec();
    Err(format!("exec dovecot: {err}"))
}

/// socrate's get_host_address_from_environment: <NAME>_ADDRESS as is, else
/// HOST_<NAME> (or the default) resolved to an IPv4 address, port kept.
fn host_address(env: &Env, name: &str, default: &str) -> Result<String, String> {
    if let Some(address) = env.get(&format!("{name}_ADDRESS")) {
        return Ok(address.clone());
    }
    let target = env.get(&format!("HOST_{name}")).map_or(default, String::as_str);
    let (host, port) = match target.rsplit_once(':') {
        Some((host, port)) => (host, Some(port)),
        None => (target, None),
    };
    let ip = resolve_ipv4(host)?;
    Ok(port.map_or(ip.clone(), |port| format!("{ip}:{port}")))
}

/// Retries for up to ~6 minutes (100 x 2-5 s) while the peer Service appears.
fn resolve_ipv4(host: &str) -> Result<String, String> {
    let mut last = String::new();
    for _ in 0..100 {
        match (host, 0).to_socket_addrs() {
            Ok(addrs) => {
                if let Some(ip) = addrs.map(|a| a.ip()).find(IpAddr::is_ipv4) {
                    return Ok(ip.to_string());
                }
                last = "no IPv4 address".into();
            }
            Err(e) => last = e.to_string(),
        }
        log!(Warning, "resolving {host}: {last}; retrying");
        let jitter = SystemTime::now().duration_since(UNIX_EPOCH).map_or(0, |d| d.subsec_millis());
        sleep(Duration::from_millis(2000 + u64::from(jitter) * 3));
    }
    Err(format!("cannot resolve {host}: {last}"))
}

/// Jinja2-compatible environment, including Python string methods (.split, .lower).
fn jinja_env() -> minijinja::Environment<'static> {
    let mut jinja = minijinja::Environment::new();
    minijinja_contrib::add_to_environment(&mut jinja);
    jinja.set_unknown_method_callback(minijinja_contrib::pycompat::unknown_method_callback);
    jinja
}

fn render(jinja: &minijinja::Environment, env: &Env, src: &Path, dst: &Path, mode: Option<u32>) -> Result<(), String> {
    let template = fs::read_to_string(src).map_err(|e| format!("{}: {e}", src.display()))?;
    let rendered = jinja.render_str(&template, env).map_err(|e| format!("{}: {e:#}", src.display()))?;
    match mode {
        Some(mode) => write(dst, &rendered, mode),
        None => fs::write(dst, rendered).map_err(|e| format!("{}: {e}", dst.display())),
    }
}

fn write(path: impl AsRef<Path>, contents: &str, mode: u32) -> Result<(), String> {
    let path = path.as_ref();
    let _ = fs::remove_file(path); // a previous 0400 copy would refuse the write
    fs::write(path, contents)
        .and_then(|()| fs::set_permissions(path, fs::Permissions::from_mode(mode)))
        .map_err(|e| format!("{}: {e}", path.display()))
}

fn passwd_ids(user: &str) -> Result<(u32, u32), String> {
    let passwd = fs::read_to_string("/etc/passwd").map_err(|e| format!("/etc/passwd: {e}"))?;
    passwd
        .lines()
        .map(|line| line.split(':').collect::<Vec<_>>())
        .find(|f| f.len() > 3 && f[0] == user)
        .and_then(|f| Some((f[2].parse().ok()?, f[3].parse().ok()?)))
        .ok_or_else(|| format!("user {user} not in /etc/passwd"))
}

fn run_ok(cmd: &mut Command) -> Result<(), String> {
    match cmd.status() {
        Ok(status) if status.success() => Ok(()),
        Ok(status) => Err(format!("{cmd:?}: {status}")),
        Err(e) => Err(format!("{cmd:?}: {e}")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn templates_render_like_jinja2() {
        let env: Env = [
            ("HOSTNAMES", "mail.x.be,other.x.be"),
            ("ANTISPAM_WEBUI_ADDRESS", "10.1.2.3:11334"),
            ("FULL_TEXT_SEARCH", "on"),
        ]
        .into_iter()
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect();
        let t = "{{ HOSTNAMES.split(\",\")[0] }}|{% set hostname,port = ANTISPAM_WEBUI_ADDRESS.split(':') %}{{ hostname }}-{{ port }}\
                 |{% if (FULL_TEXT_SEARCH or '').lower() not in ['off', 'false', '0'] %}fts{% endif %}\
                 |{% if COMPRESSION in ['gz', 'zstd'] %}z{% endif %}{% for m in (\"Trash\", \"Sent\") %}{{ m }}{% endfor %}\
                 |{{ SIEVE_SUBMISSION_HOST if SIEVE_SUBMISSION_HOST else HOSTNAMES }}\n";
        let out = jinja_env().render_str(t, &env).unwrap();
        assert_eq!(out, "mail.x.be|10.1.2.3-11334|fts|TrashSent|mail.x.be,other.x.be");
    }
}
