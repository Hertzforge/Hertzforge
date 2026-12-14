//! The owner and access list of a file or folder on Windows, read and set through
//! the system's security API, for a caller that must not trust a file others can
//! write (sds-control's agent seat setting, docs/agent-seat.md). The data types are
//! plain and exist on every system, so a decision made from them can be tested
//! anywhere; the calls exist only on Windows.

/// One entry of an access list.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Ace {
    /// The entry's type: 0 allows, 1 denies; the others (object, callback, ...)
    /// carry more than a SID and a mask.
    pub kind: u8,
    /// Its flags: 0x01 objects inherit it, 0x02 containers inherit it, 0x08 it is
    /// for inheriting only (not for this file), 0x10 it was inherited.
    pub flags: u8,
    /// The rights it allows or denies.
    pub mask: u32,
    /// Its SID as a string (`S-1-5-32-544`), for the allow and deny types.
    pub sid: Option<String>,
}

/// A file's owner and access list.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Security {
    /// The owner's SID as a string.
    pub owner: String,
    /// The access list; `None` when there is none, which lets everyone do
    /// everything.
    pub dacl: Option<Vec<Ace>>,
}

#[cfg(windows)]
pub use imp::{file_id, read, set};

#[cfg(windows)]
mod imp {
    use super::{Ace, Security};
    use std::io;
    use std::os::windows::ffi::OsStrExt;
    use std::path::Path;
    use windows_sys::Win32::Foundation::{CloseHandle, LocalFree, HANDLE, INVALID_HANDLE_VALUE};
    use windows_sys::Win32::Security::Authorization::{
        ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW,
        GetNamedSecurityInfoW, SetNamedSecurityInfoW, SDDL_REVISION_1, SE_FILE_OBJECT,
    };
    use windows_sys::Win32::Security::{
        GetAce, GetSecurityDescriptorDacl, GetSecurityDescriptorOwner, ACCESS_ALLOWED_ACE,
        ACE_HEADER, ACL, DACL_SECURITY_INFORMATION, OWNER_SECURITY_INFORMATION,
        PROTECTED_DACL_SECURITY_INFORMATION, PSECURITY_DESCRIPTOR, PSID,
    };
    use windows_sys::Win32::Storage::FileSystem::{
        CreateFileW, GetFileInformationByHandle, BY_HANDLE_FILE_INFORMATION,
        FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_READ_ATTRIBUTES,
        FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE, OPEN_EXISTING,
    };

    fn wide(s: &std::ffi::OsStr) -> Vec<u16> {
        s.encode_wide().chain(Some(0)).collect()
    }

    /// Memory the system allocated for an answer, freed when dropped.
    struct Local(*mut core::ffi::c_void);

    impl Drop for Local {
        fn drop(&mut self) {
            if !self.0.is_null() {
                // SAFETY: the pointer came from the system's allocator (a
                // descriptor or a string it made) and is freed once, here.
                unsafe { LocalFree(self.0) };
            }
        }
    }

    fn sid_string(sid: PSID) -> io::Result<String> {
        let mut out: *mut u16 = std::ptr::null_mut();
        // SAFETY: `sid` points into a descriptor alive for the call; `out` is a
        // valid out-pointer; the string the system makes is freed by `_free`.
        if unsafe { ConvertSidToStringSidW(sid, &mut out) } == 0 {
            return Err(io::Error::last_os_error());
        }
        let _free = Local(out.cast());
        let mut n = 0usize;
        // SAFETY: the system wrote a NUL-terminated string at `out`.
        let units = unsafe {
            while *out.add(n) != 0 {
                n += 1;
            }
            std::slice::from_raw_parts(out, n)
        };
        Ok(String::from_utf16_lossy(units))
    }

    /// The owner and access list of the file or folder at `path`.
    pub fn read(path: &Path) -> io::Result<Security> {
        let name = wide(path.as_os_str());
        let mut owner: PSID = std::ptr::null_mut();
        let mut dacl: *mut ACL = std::ptr::null_mut();
        let mut sd: PSECURITY_DESCRIPTOR = std::ptr::null_mut();
        // SAFETY: `name` is NUL-terminated and outlives the call; the out-pointers
        // are valid; the group and the system list are not asked for (null). The
        // owner and list point into `sd`, freed by `_sd` after they are read.
        let err = unsafe {
            GetNamedSecurityInfoW(
                name.as_ptr(),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                &mut owner,
                std::ptr::null_mut(),
                &mut dacl,
                std::ptr::null_mut(),
                &mut sd,
            )
        };
        if err != 0 {
            return Err(io::Error::from_raw_os_error(err as i32));
        }
        let _sd = Local(sd);
        if owner.is_null() {
            return Err(io::Error::other("it has no owner"));
        }
        let owner = sid_string(owner)?;
        let dacl = if dacl.is_null() {
            None
        } else {
            Some(aces(dacl)?)
        };
        Ok(Security { owner, dacl })
    }

    fn aces(acl: *const ACL) -> io::Result<Vec<Ace>> {
        // SAFETY: `acl` points to an access list inside a descriptor alive for
        // the call.
        let count = unsafe { (*acl).AceCount };
        let mut out = Vec::with_capacity(usize::from(count));
        for i in 0..u32::from(count) {
            let mut p: *mut core::ffi::c_void = std::ptr::null_mut();
            // SAFETY: `i` is below the list's count; `p` is a valid out-pointer.
            if unsafe { GetAce(acl, i, &mut p) } == 0 {
                return Err(io::Error::last_os_error());
            }
            // SAFETY: every entry begins with its header, and in every standard
            // type the mask follows it; allow (0) and deny (1) entries have the
            // ACCESS_ALLOWED_ACE layout, their SID beginning at `SidStart`.
            let (header, mask, sid) = unsafe {
                let header = *(p as *const ACE_HEADER);
                let ace = p as *const ACCESS_ALLOWED_ACE;
                let mask = (*ace).Mask;
                let sid = if header.AceType <= 1 {
                    Some(sid_string(std::ptr::addr_of!((*ace).SidStart) as PSID)?)
                } else {
                    None
                };
                (header, mask, sid)
            };
            out.push(Ace {
                kind: header.AceType,
                flags: header.AceFlags,
                mask,
                sid,
            });
        }
        Ok(out)
    }

    /// Give the file or folder at `path` the owner and the access list `sddl`
    /// names, the list protected (not inherited from the folder above).
    pub fn set(path: &Path, sddl: &str) -> io::Result<()> {
        let text = wide(std::ffi::OsStr::new(sddl));
        let mut sd: PSECURITY_DESCRIPTOR = std::ptr::null_mut();
        // SAFETY: `text` is NUL-terminated and outlives the call; `sd` is a valid
        // out-pointer, freed by `_sd`; the size is not asked for (null).
        if unsafe {
            ConvertStringSecurityDescriptorToSecurityDescriptorW(
                text.as_ptr(),
                SDDL_REVISION_1,
                &mut sd,
                std::ptr::null_mut(),
            )
        } == 0
        {
            return Err(io::Error::last_os_error());
        }
        let _sd = Local(sd);
        let mut owner: PSID = std::ptr::null_mut();
        let mut dacl: *mut ACL = std::ptr::null_mut();
        let mut present = 0;
        let mut defaulted = 0;
        // SAFETY: `sd` is the descriptor made above; the out-pointers are valid,
        // and what they receive points into `sd`, alive until the end.
        let ok = unsafe {
            GetSecurityDescriptorOwner(sd, &mut owner, &mut defaulted) != 0
                && GetSecurityDescriptorDacl(sd, &mut present, &mut dacl, &mut defaulted) != 0
        };
        if !ok {
            return Err(io::Error::last_os_error());
        }
        if present == 0 || dacl.is_null() || owner.is_null() {
            return Err(io::Error::other(
                "the descriptor names no owner or access list",
            ));
        }
        let name = wide(path.as_os_str());
        // SAFETY: `name` is NUL-terminated; `owner` and `dacl` point into `sd`;
        // the group and the system list are left as they are (null).
        let err = unsafe {
            SetNamedSecurityInfoW(
                name.as_ptr(),
                SE_FILE_OBJECT,
                OWNER_SECURITY_INFORMATION
                    | DACL_SECURITY_INFORMATION
                    | PROTECTED_DACL_SECURITY_INFORMATION,
                owner,
                std::ptr::null_mut(),
                dacl,
                std::ptr::null(),
            )
        };
        if err != 0 {
            return Err(io::Error::from_raw_os_error(err as i32));
        }
        Ok(())
    }
    /// An open file or folder, closed when dropped.
    struct Handle(HANDLE);

    impl Drop for Handle {
        fn drop(&mut self) {
            // SAFETY: the handle was opened by `file_id` and is closed once.
            unsafe { CloseHandle(self.0) };
        }
    }

    /// The identity of the file or folder at `path`: its volume's serial number
    /// and its file index, the same for every name it has (a hard link, a
    /// junction or mapped drive to its folder, another spelling of the path).
    /// `follow`: the file a link or junction names, else the link itself. Opened
    /// for its attributes alone, with backup semantics so a folder opens too, and
    /// shared every way, so no one else's use of it is disturbed.
    pub fn file_id(path: &Path, follow: bool) -> io::Result<(u64, u64)> {
        let name = wide(path.as_os_str());
        let flags = if follow {
            FILE_FLAG_BACKUP_SEMANTICS
        } else {
            FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT
        };
        // SAFETY: `name` is NUL-terminated and outlives the call; no security
        // attributes or template are passed (null).
        let h = unsafe {
            CreateFileW(
                name.as_ptr(),
                FILE_READ_ATTRIBUTES,
                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                std::ptr::null(),
                OPEN_EXISTING,
                flags,
                std::ptr::null_mut(),
            )
        };
        if h == INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        let h = Handle(h);
        // SAFETY: plain data, all zeros is a valid value.
        let mut info: BY_HANDLE_FILE_INFORMATION = unsafe { std::mem::zeroed() };
        // SAFETY: `h` is open; `info` is a valid out-pointer.
        if unsafe { GetFileInformationByHandle(h.0, &mut info) } == 0 {
            return Err(io::Error::last_os_error());
        }
        Ok((
            u64::from(info.dwVolumeSerialNumber),
            (u64::from(info.nFileIndexHigh) << 32) | u64::from(info.nFileIndexLow),
        ))
    }
}
