//! ImagiroMail imap container entrypoint. Replaces Mailu's start.py (socrate),
//! podop and the Python allowlist hook with one binary:
//!
//!   imagiromail-imap [start]                         render config, start `dict`, exec dovecot
//!   imagiromail-imap dict [SOCKET]                   Dovecot dict proxy -> admin /internal/dovecot
//!   imagiromail-imap allowlist add|remove USER ADMIN  imapsieve hook (message on stdin)

mod admin;
mod allowlist;
mod dict;
mod log;
mod start;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let result = match args.first().map(String::as_str) {
        None | Some("start") => start::run(),
        Some("dict") => dict::run(args.get(1).map_or(dict::SOCKET, String::as_str)),
        Some("allowlist") => {
            allowlist::run(&args[1..]);
            Ok(())
        }
        Some(other) => Err(format!("unknown command {other:?} (start|dict|allowlist)")),
    };
    if let Err(err) = result {
        log!(Error, "{err}");
        std::process::exit(1);
    }
}
