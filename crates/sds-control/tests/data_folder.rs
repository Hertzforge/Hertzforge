//! No test or example of this crate starts a service on the data folder of whoever runs it.

use std::path::Path;

/// Every service options literal that takes its other fields from the default names a data
/// folder of its own: the default is the real one in the home folder.
#[test]
fn every_service_started_here_names_its_data_folder() {
    fn sources(dir: &Path, into: &mut Vec<std::path::PathBuf>) {
        for entry in std::fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.is_dir() {
                sources(&path, into);
            } else if path.extension().is_some_and(|e| e == "rs") {
                into.push(path);
            }
        }
    }
    let here = Path::new(env!("CARGO_MANIFEST_DIR"));
    let mut files = Vec::new();
    sources(&here.join("tests"), &mut files);
    sources(&here.join("examples"), &mut files);
    let default = concat!("ServiceOptions::", "default()");
    let mut seen = 0;
    for file in files {
        let text = std::fs::read_to_string(&file).unwrap();
        for (at, _) in text.match_indices(default) {
            seen += 1;
            let literal = text[..at]
                .rfind("ServiceOptions {")
                .map(|from| &text[from..at]);
            assert!(
                literal.is_some_and(|l| l.contains("data_root") && !l.contains(';')),
                "{} starts a service on the default data folder",
                file.display()
            );
        }
    }
    assert!(seen > 3, "the search found {seen} services");
}
