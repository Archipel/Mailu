//! Minimal stderr logger; LOG_LEVEL takes Python logging names, as before.

use std::sync::OnceLock;

#[derive(Clone, Copy, PartialEq, PartialOrd)]
pub enum Level {
    Debug,
    Info,
    Warning,
    Error,
}

pub fn enabled(level: Level) -> bool {
    static THRESHOLD: OnceLock<Level> = OnceLock::new();
    level
        >= *THRESHOLD.get_or_init(|| {
            match std::env::var("LOG_LEVEL").unwrap_or_default().to_ascii_uppercase().as_str() {
                "DEBUG" => Level::Debug,
                "INFO" => Level::Info,
                "ERROR" | "CRITICAL" => Level::Error,
                _ => Level::Warning,
            }
        })
}

#[macro_export]
macro_rules! log {
    ($level:ident, $($arg:tt)*) => {
        if $crate::log::enabled($crate::log::Level::$level) {
            eprintln!("imagiromail-imap {}: {}", stringify!($level), format_args!($($arg)*));
        }
    };
}
