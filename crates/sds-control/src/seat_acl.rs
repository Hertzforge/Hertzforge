//! Windows' file rules for the agent seat setting (docs/agent-seat.md): what the
//! owner and access list of the setting's folder and file must be for the service
//! to honour them, decided from `hertzforge_capture::winsec::Security` (read on
//! Windows only, through the system's security API). The decision is plain code,
//! tested on every system; the reading and setting run only on Windows.
//!
//! The rule is an allowlist: the owner is Administrators or SYSTEM, and no entry
//! lets anyone but SYSTEM, Administrators or TrustedInstaller write, append,
//! delete, or change the list or the owner. Users, Authenticated Users, Everyone,
//! INTERACTIVE and every single account are refused such rights, whether the entry
//! applies to the file itself or is only inherited by what is made inside. An
//! entry of a type this check does not read, or no list at all, is refused too.

use hertzforge_capture::winsec::{Ace, Security};

pub const SYSTEM: &str = "S-1-5-18";
pub const ADMINISTRATORS: &str = "S-1-5-32-544";
pub const TRUSTED_INSTALLER: &str =
    "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464";
const CREATOR_OWNER: &str = "S-1-3-0";
const CREATOR_GROUP: &str = "S-1-3-1";

/// The folder's owner and list as the admin command sets them: Administrators
/// own it; SYSTEM and Administrators have full control; Users may read and list
/// (the service reads the setting as an ordinary account). Protected: nothing is
/// inherited from `C:\ProgramData`, which lets Users make files in its folders.
pub const FOLDER_SDDL: &str = "O:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;0x1200a9;;;BU)";
/// A file in the folder that the service reads (the setting, the station certificate):
/// the folder's owner and list, set on the file itself. Set explicitly because an
/// elevated account's files are not owned by Administrators everywhere (the
/// "default owner for objects created by members of the Administrators group" policy,
/// and the built-in Administrator account on a CI runner, make the creator the owner).
pub const FILE_SDDL: &str = "O:BAD:PAI(A;;FA;;;SY)(A;;FA;;;BA)(A;;0x1200a9;;;BU)";
/// The admin password file's: SYSTEM and Administrators alone.
pub const PASSWORD_SDDL: &str = "O:BAD:PAI(A;;FA;;;SY)(A;;FA;;;BA)";

/// The rights that change a file or what is in a folder: write data (add a
/// file), append data (add a folder), write extended attributes, delete a child,
/// write attributes, delete, change the list, change the owner, and the generic
/// write, all and maximum rights.
pub const WRITE_RIGHTS: u32 = 0x0000_0002
    | 0x0000_0004
    | 0x0000_0010
    | 0x0000_0040
    | 0x0000_0100
    | 0x0001_0000
    | 0x0004_0000
    | 0x0008_0000
    | 0x0200_0000
    | 0x1000_0000
    | 0x4000_0000;
const INHERIT_ONLY: u8 = 0x08;
const ALLOWED: u8 = 0;
const DENIED: u8 = 1;

fn who(sid: &str) -> String {
    let name = match sid {
        "S-1-1-0" => "Everyone",
        "S-1-5-11" => "Authenticated Users",
        "S-1-5-32-545" => "Users",
        "S-1-5-4" => "INTERACTIVE",
        "S-1-5-32-546" => "Guests",
        "S-1-5-7" => "ANONYMOUS LOGON",
        CREATOR_OWNER => "CREATOR OWNER",
        _ => return sid.to_owned(),
    };
    format!("{name} ({sid})")
}

/// Why `sec` breaks the rule, if it does: words that follow "its folder <path>"
/// or "its file <path>".
pub fn verdict(sec: &Security) -> Result<(), String> {
    if sec.owner != ADMINISTRATORS && sec.owner != SYSTEM {
        return Err(format!(
            "is owned by {}, not by Administrators or SYSTEM",
            who(&sec.owner)
        ));
    }
    let Some(aces) = &sec.dacl else {
        return Err("has no access list, which lets everyone write it".into());
    };
    for Ace {
        kind,
        flags,
        mask,
        sid,
    } in aces
    {
        match *kind {
            DENIED => {}
            ALLOWED => {
                let sid = sid.as_deref().unwrap_or("");
                let trusted = [SYSTEM, ADMINISTRATORS, TRUSTED_INSTALLER].contains(&sid)
                    || (flags & INHERIT_ONLY != 0 && [CREATOR_OWNER, CREATOR_GROUP].contains(&sid));
                if !trusted && mask & WRITE_RIGHTS != 0 {
                    return Err(format!(
                        "lets {} write or change it (rights 0x{:x})",
                        who(sid),
                        mask & WRITE_RIGHTS
                    ));
                }
            }
            other => {
                return Err(format!(
                    "has an access entry of a type this check does not read ({other})"
                ))
            }
        }
    }
    Ok(())
}

/// The file rule's answer from what reading the owner and list gave: refused when
/// they could not be read (the seat stays off and the service says why).
pub fn rules(read: std::io::Result<Security>) -> Result<(), String> {
    match read {
        Ok(sec) => verdict(&sec),
        Err(e) => Err(format!(
            "has an owner and access list that cannot be read ({e}), so they cannot be checked"
        )),
    }
}

/// The rights that read a file's contents: read data, read extended attributes,
/// and the generic read, all and maximum rights.
pub const READ_RIGHTS: u32 = 0x0000_0001 | 0x0000_0008 | 0x0200_0000 | 0x1000_0000 | 0x8000_0000;

/// Why the admin password file's `sec` breaks its rule, if it does: the folder's
/// rule ([`verdict`]), and no entry lets anyone but SYSTEM, Administrators or
/// TrustedInstaller read it either.
pub fn private_verdict(sec: &Security) -> Result<(), String> {
    verdict(sec)?;
    for Ace {
        kind, mask, sid, ..
    } in sec.dacl.iter().flatten()
    {
        let sid = sid.as_deref().unwrap_or("");
        if *kind == ALLOWED
            && ![SYSTEM, ADMINISTRATORS, TRUSTED_INSTALLER].contains(&sid)
            && mask & READ_RIGHTS != 0
        {
            return Err(format!(
                "lets {} read it (rights 0x{:x})",
                who(sid),
                mask & READ_RIGHTS
            ));
        }
    }
    Ok(())
}

/// The password file's rule from what reading its owner and list gave. The admin
/// command (`admin`, elevated) must read them and is refused when it cannot. The
/// service, an ordinary account, may be denied the reading by the very list the
/// rule asks for; it then relies on the admin command, which checks them before
/// each change. Any other failure to read refuses.
pub fn private_rules(read: std::io::Result<Security>, admin: bool) -> Result<(), String> {
    match read {
        Ok(sec) => private_verdict(&sec),
        Err(e) if !admin && e.kind() == std::io::ErrorKind::PermissionDenied => Ok(()),
        Err(e) => Err(format!(
            "has an owner and access list that cannot be read ({e}), so they cannot be checked"
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The descriptor an SDDL string names, as far as these tests write them: the
    /// owner, then `D:` with its flags and `(A|D;flags;rights;;;sid)` entries.
    fn parse_sddl(s: &str) -> Security {
        let sid = |a: &str| -> String {
            match a {
                "SY" => SYSTEM.into(),
                "BA" => ADMINISTRATORS.into(),
                "BU" => "S-1-5-32-545".into(),
                "WD" => "S-1-1-0".into(),
                "AU" => "S-1-5-11".into(),
                "IU" => "S-1-5-4".into(),
                "CO" => CREATOR_OWNER.into(),
                other => other.into(),
            }
        };
        let rest = s.strip_prefix("O:").unwrap();
        let (owner, rest) = rest.split_at(rest.find("D:").unwrap());
        let body = &rest[2..];
        let aces_at = body.find('(').unwrap_or(body.len());
        let dacl = if &body[..aces_at] == "NO_ACCESS_CONTROL" {
            None
        } else {
            Some(
                body[aces_at..]
                    .split(')')
                    .filter(|a| !a.is_empty())
                    .map(|a| {
                        let f: Vec<&str> = a.trim_start_matches('(').split(';').collect();
                        let mut flags = 0u8;
                        for (code, bit) in [("OI", 0x01), ("CI", 0x02), ("IO", 0x08), ("ID", 0x10)]
                        {
                            if f[1].contains(code) {
                                flags |= bit;
                            }
                        }
                        let mask = match f[2] {
                            "FA" => 0x001f_01ff,
                            "FR" => 0x0012_0089,
                            "FX" => 0x0012_00a0,
                            "FW" => 0x0012_0116,
                            "GA" => 0x1000_0000,
                            "GR" => 0x8000_0000,
                            "GW" => 0x4000_0000,
                            "WD" => 0x0004_0000,
                            "WO" => 0x0008_0000,
                            "SD" => 0x0001_0000,
                            h => u32::from_str_radix(h.trim_start_matches("0x"), 16).unwrap(),
                        };
                        let kind = match f[0] {
                            "A" => ALLOWED,
                            "D" => DENIED,
                            "XA" => 9,
                            other => panic!("{other}"),
                        };
                        Ace {
                            kind,
                            flags,
                            mask,
                            sid: (kind <= 1).then(|| sid(f[5])),
                        }
                    })
                    .collect(),
            )
        };
        Security {
            owner: sid(owner),
            dacl,
        }
    }

    #[test]
    fn what_the_admin_command_sets_passes() {
        assert_eq!(verdict(&parse_sddl(FOLDER_SDDL)), Ok(()));
        assert_eq!(verdict(&parse_sddl(PASSWORD_SDDL)), Ok(()));
        assert_eq!(verdict(&parse_sddl(FILE_SDDL)), Ok(()));
        // SYSTEM may own it too, and a deny entry takes nothing away from the rule.
        assert_eq!(
            verdict(&parse_sddl("O:SYD:PAI(A;;FA;;;SY)(D;;FA;;;WD)(A;;FR;;;BU)")),
            Ok(())
        );
        // CREATOR OWNER's inherit-only entry gives nothing to the folder itself.
        assert_eq!(
            verdict(&parse_sddl("O:BAD:(A;;FA;;;BA)(A;OICIIO;GA;;;CO)")),
            Ok(())
        );
    }

    #[test]
    fn an_owner_other_than_administrators_or_system_is_refused() {
        let why = verdict(&parse_sddl("O:S-1-5-21-1-2-3-1001D:PAI(A;;FA;;;BA)")).unwrap_err();
        assert!(why.contains("is owned by S-1-5-21-1-2-3-1001"), "{why}");
        let why = verdict(&parse_sddl("O:BUD:PAI(A;;FA;;;BA)")).unwrap_err();
        assert!(why.contains("Users"), "{why}");
    }

    #[test]
    fn anyone_else_who_may_write_is_refused() {
        for (sddl, word) in [
            // What C:\ProgramData gives its new folders: Users may add files.
            (
                "O:BAD:AI(A;OICIID;FA;;;SY)(A;OICIID;FA;;;BA)(A;CIID;0x116;;;BU)",
                "Users",
            ),
            ("O:BAD:P(A;;FA;;;BA)(A;;0x2;;;BU)", "Users"),
            ("O:BAD:P(A;;FA;;;BA)(A;;0x4;;;AU)", "Authenticated Users"),
            ("O:BAD:P(A;;FA;;;BA)(A;;WD;;;WD)", "Everyone"),
            ("O:BAD:P(A;;FA;;;BA)(A;;WO;;;IU)", "INTERACTIVE"),
            (
                "O:BAD:P(A;;FA;;;BA)(A;;SD;;;S-1-5-21-1-2-3-1001)",
                "S-1-5-21-1-2-3-1001",
            ),
            (
                "O:BAD:P(A;;FA;;;BA)(A;;GW;;;S-1-5-21-1-2-3-1001)",
                "S-1-5-21-1-2-3-1001",
            ),
            // Inherited by what is made inside: refused as well.
            ("O:BAD:P(A;;FA;;;BA)(A;OICIIO;FA;;;BU)", "Users"),
        ] {
            let why = verdict(&parse_sddl(sddl)).unwrap_err();
            assert!(why.contains(word) && why.contains("write"), "{sddl}: {why}");
        }
    }

    #[test]
    fn what_cannot_be_checked_is_refused() {
        let why = verdict(&parse_sddl("O:BAD:NO_ACCESS_CONTROL")).unwrap_err();
        assert!(why.contains("no access list"), "{why}");
        let why = verdict(&parse_sddl("O:BAD:P(A;;FA;;;BA)(XA;;FA;;;BU)")).unwrap_err();
        assert!(why.contains("does not read"), "{why}");
        let why = rules(Err(std::io::Error::from(
            std::io::ErrorKind::PermissionDenied,
        )))
        .unwrap_err();
        assert!(why.contains("cannot be read"), "{why}");
        // Reading what is only read is fine.
        assert_eq!(
            verdict(&parse_sddl("O:BAD:P(A;;FA;;;BA)(A;;FR;;;WD)(A;;FX;;;BU)")),
            Ok(())
        );
    }

    /// The admin password file: its rule is the folder's, and no one but SYSTEM,
    /// Administrators or TrustedInstaller may read it either.
    #[test]
    fn the_password_file_may_be_read_by_administrators_alone() {
        assert_eq!(private_verdict(&parse_sddl(PASSWORD_SDDL)), Ok(()));
        for (sddl, word) in [
            // The folder's own list lets Users read: not for this file.
            (FOLDER_SDDL, "Users"),
            ("O:BAD:P(A;;FA;;;BA)(A;;FR;;;WD)", "Everyone"),
            ("O:BAD:P(A;;FA;;;BA)(A;;GR;;;AU)", "Authenticated Users"),
            (
                "O:BAD:P(A;;FA;;;BA)(A;;0x1;;;S-1-5-21-1-2-3-1001)",
                "S-1-5-21-1-2-3-1001",
            ),
            ("O:BAD:P(A;;FA;;;BA)(A;;GA;;;IU)", "INTERACTIVE"),
        ] {
            let why = private_verdict(&parse_sddl(sddl)).unwrap_err();
            assert!(why.contains(word), "{sddl}: {why}");
        }
        // The folder's rule holds too: the owner, and writing.
        let why = private_verdict(&parse_sddl("O:BUD:PAI(A;;FA;;;BA)")).unwrap_err();
        assert!(why.contains("owned by"), "{why}");
        let why = private_verdict(&parse_sddl("O:BAD:P(A;;FA;;;BA)(A;;0x2;;;BU)")).unwrap_err();
        assert!(why.contains("write"), "{why}");
        // Seeing that it is there (attributes, the right to run it) reads nothing.
        assert_eq!(
            private_verdict(&parse_sddl("O:BAD:P(A;;FA;;;BA)(A;;FX;;;BU)")),
            Ok(())
        );
    }

    /// The admin command must read the password file's list; the service, when the
    /// list keeps it out, relies on the admin command's check at each change; any
    /// other failure refuses both.
    #[test]
    fn the_service_may_be_kept_from_the_password_file_list_but_the_admin_may_not() {
        let denied = || Err(std::io::Error::from(std::io::ErrorKind::PermissionDenied));
        assert_eq!(private_rules(denied(), false), Ok(()));
        let why = private_rules(denied(), true).unwrap_err();
        assert!(why.contains("cannot be read"), "{why}");
        let other = || Err(std::io::Error::from(std::io::ErrorKind::Other));
        assert!(private_rules(other(), false).is_err());
        assert!(private_rules(other(), true).is_err());
        assert!(private_rules(Ok(parse_sddl(FOLDER_SDDL)), false).is_err());
        assert_eq!(private_rules(Ok(parse_sddl(PASSWORD_SDDL)), true), Ok(()));
    }
}
