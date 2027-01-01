//! `print_page`: a page the app has made, opened in the system's browser to be printed.
//!
//! The app's web view does not print a page that asks to be (WebKit leaves `window.print()` to
//! the app embedding it), so a page to print is written to the temporary folder and opened where
//! printing works. The page asks for the print dialog itself.

use std::path::{Path, PathBuf};

/// The file a page named `name` is written to: only letters, digits and a few marks of the name
/// are kept, so it names a file in the folder and nothing else.
fn page_path(folder: &Path, name: &str) -> PathBuf {
    let stem: String = name
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || " ()-_".contains(c) {
                c
            } else {
                '_'
            }
        })
        .collect();
    let stem = stem.trim();
    folder.join(format!(
        "{}.html",
        if stem.is_empty() { "Page" } else { stem }
    ))
}

/// The command that opens `path` with the system's handler for it.
fn open_command(path: &Path) -> std::process::Command {
    if cfg!(target_os = "macos") {
        let mut c = std::process::Command::new("open");
        c.arg(path);
        c
    } else if cfg!(windows) {
        let mut c = std::process::Command::new("explorer");
        c.arg(path);
        c
    } else {
        let mut c = std::process::Command::new("xdg-open");
        c.arg(path);
        c
    }
}

#[tauri::command]
pub fn print_page(name: String, html: String) -> Result<(), String> {
    let folder = std::env::temp_dir().join("Hertzforge print");
    std::fs::create_dir_all(&folder).map_err(|e| format!("{}: {e}", folder.display()))?;
    let path = page_path(&folder, &name);
    std::fs::write(&path, html).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut child = open_command(&path)
        .spawn()
        .map_err(|e| format!("The browser could not be opened: {e}"))?;
    // reaped off the caller's thread, so nothing is left behind
    std::thread::spawn(move || {
        let _ = child.wait();
    });
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_page_stays_in_its_folder_whatever_it_is_called() {
        let f = Path::new("print");
        for (name, file) in [
            ("CAL-20261231-193042", "CAL-20261231-193042.html"),
            ("../../etc/x", "______etc_x.html"),
            ("", "Page.html"),
        ] {
            assert_eq!(page_path(f, name), f.join(file));
        }
    }
}
