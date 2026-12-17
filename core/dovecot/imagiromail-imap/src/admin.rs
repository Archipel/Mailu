//! Shared bits for talking to the admin's /internal/dovecot API.

use std::time::Duration;

use hmac::{Hmac, Mac};
use percent_encoding::{AsciiSet, NON_ALPHANUMERIC, utf8_percent_encode};
use sha2::Sha256;

pub const API_PATH: &str = "/internal/dovecot/";

/// Python's urllib.parse.quote() default: keeps alphanumerics, `_.-~` and `/`.
const QUOTE_KEEP: &AsciiSet = &NON_ALPHANUMERIC
    .remove(b'_')
    .remove(b'.')
    .remove(b'-')
    .remove(b'~')
    .remove(b'/');

pub fn quote(s: &str) -> String {
    utf8_percent_encode(s, QUOTE_KEEP).to_string()
}

pub fn base_url(admin_address: &str) -> String {
    format!("http://{admin_address}{API_PATH}")
}

/// HTTP agent with a 10 s overall timeout; status codes are returned, not errors.
pub fn agent() -> ureq::Agent {
    ureq::Agent::config_builder()
        .timeout_global(Some(Duration::from_secs(10)))
        .http_status_as_error(false)
        .build()
        .into()
}

pub fn hmac_hex(key: &[u8], msg: &[u8]) -> String {
    let mut mac = Hmac::<Sha256>::new_from_slice(key).expect("HMAC takes any key length");
    mac.update(msg);
    hex::encode(mac.finalize().into_bytes())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quote_matches_python() {
        // python3 -c 'from urllib.parse import quote; print(quote("quota/storage/a+b@x.be"))'
        assert_eq!(quote("quota/storage/a+b@x.be"), "quota/storage/a%2Bb%40x.be");
        assert_eq!(quote("sieve/name/default/é ~_.-"), "sieve/name/default/%C3%A9%20~_.-");
    }

    #[test]
    fn hmac_matches_python() {
        // python3 -c 'import hmac,hashlib; print(hmac.new(b"k", b"mailu-allowlist", hashlib.sha256).hexdigest())'
        assert_eq!(
            hmac_hex(b"k", b"mailu-allowlist"),
            "85ee17c655b4b16467a3fd2afb3338f2370ae4ebdbc2f3f0371a0dcee143cb9e"
        );
    }
}
