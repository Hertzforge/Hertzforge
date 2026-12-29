//! The CORE (Rust) build stamp.
//!
//! Why it exists: there was no Rust build stamp. The webview has had a
//! vite stamp for a while; the Rust half had nothing, so a running app could not say
//! which core it was. That matters most in exactly the situation where you cannot ask:
//! a bench session where a fix was built on one machine, copied to another, and the
//! symptom did not change.
//!
//! # What it is
//!
//! Four compile-time constants, embedded by `build.rs`:
//!
//! | Constant | Source | Absent |
//! |---|---|---|
//! | [`GIT_SHA`] | `git rev-parse --short HEAD` | `"unknown"` |
//! | [`GIT_DIRTY`] | `git status --porcelain` non-empty | `false` |
//! | [`BUILD_HOST`] | `hostname` / `%COMPUTERNAME%` (`build-host` feature) | `"unknown"` |
//! | [`BUILD_TARGET`] | cargo's `TARGET` | `"unknown"` |
//!
//! # Where stamps are compared
//!
//! The control daemon copies this stamp into the protocol's mirror of it,
//! `hertzforge_protocol::CoreStamp`, which rides the `Hello` handshake. Two stamps
//! are compared there (`CoreStamp::compare`), and the result is reported, never
//! used to refuse a connection.

use serde::{Deserialize, Serialize};

/// Short git SHA of the commit this core was built from; `"unknown"` outside a git tree.
pub const GIT_SHA: &str = env!("HERTZFORGE_BUILD_SHA");

/// Whether the working tree had uncommitted TRACKED changes at build time.
/// `false` outside a git tree - absence of evidence is not a clean tree, and the
/// `"unknown"` sha alongside it says so.
pub const GIT_DIRTY: bool = matches!(env!("HERTZFORGE_BUILD_DIRTY").as_bytes(), [b'1']);

/// The machine this core was built on; `"unknown"` if it could not be determined, and
/// always `"unknown"` unless the crate was built with the `build-host` feature.
pub const BUILD_HOST: &str = env!("HERTZFORGE_BUILD_HOST");

/// The target triple this core was built for; `"unknown"` if cargo did not say.
pub const BUILD_TARGET: &str = env!("HERTZFORGE_BUILD_TARGET");

/// The core build stamp, as a value. The control daemon copies it into the protocol's
/// `CoreStamp` for the `Hello` handshake.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct BuildInfo {
    /// Short git SHA, or `"unknown"`.
    pub sha: String,
    /// Uncommitted tracked changes at build time.
    pub dirty: bool,
    /// Build host, or `"unknown"`.
    pub host: String,
    /// Target triple, or `"unknown"`.
    pub target: String,
}

/// This build's stamp.
pub fn build_info() -> BuildInfo {
    BuildInfo {
        sha: GIT_SHA.to_string(),
        dirty: GIT_DIRTY,
        host: BUILD_HOST.to_string(),
        target: BUILD_TARGET.to_string(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The constants exist and are non-empty on every build, including one with no
    /// git available. A blank stamp would read as a field that was never wired.
    #[test]
    fn the_stamp_is_always_populated() {
        assert!(!GIT_SHA.is_empty());
        assert!(!BUILD_HOST.is_empty());
        assert!(!BUILD_TARGET.is_empty());
        let info = build_info();
        assert_eq!(info.sha, GIT_SHA);
        assert_eq!(info.dirty, GIT_DIRTY);
    }

    /// Without the `build-host` feature the build machine's name is never embedded:
    /// an open build cannot leak it, and the stamp says "unknown" rather than guessing.
    #[cfg(not(feature = "build-host"))]
    #[test]
    fn the_build_host_is_not_embedded_without_the_feature() {
        assert_eq!(BUILD_HOST, "unknown");
        assert_eq!(build_info().host, "unknown");
    }

    /// In THIS repository the build script really did find git - so the stamp is
    /// evidence, not a placeholder that happens to compile. Skipped honestly when the
    /// build genuinely had no git tree (a source-tarball build), because asserting a
    /// sha there would be asserting something false.
    #[test]
    fn the_sha_is_a_real_sha_when_git_was_available() {
        if GIT_SHA == "unknown" {
            return; // No git at build time: nothing to verify, and nothing claimed.
        }
        assert!(GIT_SHA.len() >= 7, "short sha too short: {GIT_SHA}");
        assert!(
            GIT_SHA.chars().all(|c| c.is_ascii_hexdigit()),
            "not a hex sha: {GIT_SHA}"
        );
    }

    #[test]
    fn build_info_round_trips_through_json_in_camel_case() {
        let info = build_info();
        let text = serde_json::to_string(&info).unwrap();
        let back: BuildInfo = serde_json::from_str(&text).unwrap();
        assert_eq!(back, info);
        assert!(text.contains("\"sha\""), "{text}");
        assert!(text.contains("\"dirty\""), "{text}");
    }
}
