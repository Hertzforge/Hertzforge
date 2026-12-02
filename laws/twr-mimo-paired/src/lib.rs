//! The built-in MIMO TWR law `paired` as a law file. Its source is the SDK's
//! MIMO TWR template, the law a contributor starts from: read
//! `crates/hertzforge-law-sdk/template/twr-mimo/src/law.rs`.

#[path = "../../../crates/hertzforge-law-sdk/template/twr-mimo/src/law.rs"]
mod law;

hertzforge_law_sdk::export_twr_mimo_law!(law::Paired);
