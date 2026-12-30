//! Optional check in the application, independent of the encrypted backup.
//! This is not a defence against a process with the owner's file permissions.
use super::*;

unsafe extern "C" {
    fn sodium_memcmp(a: *const libc::c_void, b: *const libc::c_void, n: usize) -> i32;
}

pub(super) struct Access {
    previous: Option<Secret>,
    replacement: Option<Secret>,
}

fn current(dir: &Path) -> Result<Option<Secret>> {
    let v = read(&dir.join("diary.guard"), true, SALT + KEY)?;
    if v.as_ref().is_some_and(|s| s.0.len() != SALT + KEY) {
        return Err(BAD.into());
    }
    Ok(v)
}

pub(super) fn protected(dir: &Path) -> Result<bool> {
    Ok(current(dir)?.is_some())
}

fn first_line() -> Result<Secret> {
    if io::stdin().is_terminal() {
        return Err("Дневник защищён. Передайте пароль первой строкой через stdin.".into());
    }
    let mut secret = Secret(Vec::with_capacity(1026));
    for b in io::stdin().lock().bytes().take(1026) {
        let v = b.map_err(|_| IO)?;
        if v == b'\n' {
            break;
        }
        secret.0.push(v);
    }
    if secret.0.last() == Some(&b'\r') {
        secret.0.pop();
    }
    if !(12..=1024).contains(&secret.0.len())
        || !std::str::from_utf8(&secret.0).is_ok_and(valid_line)
    {
        return Err("Дневник защищён. Проверьте пароль.".into());
    }
    Ok(secret)
}

impl Access {
    // Read stdin and derive keys before taking the profile lock. A waiting
    // reader must never stall keyboard handling in another application.
    pub(super) fn prepare(dir: &Path, action: &str, password: Option<Secret>) -> Result<Self> {
        let previous = current(dir)?;
        if let Some(record) = &previous {
            let (salt, expected) = record.0.split_at(SALT);
            let password = match password {
                Some(password)
                    if (12..=1024).contains(&password.0.len())
                        && std::str::from_utf8(&password.0).is_ok_and(valid_line) =>
                {
                    password
                }
                Some(_) => return Err("Дневник защищён. Проверьте пароль.".into()),
                None => first_line()?,
            };
            let derived = transfer_key(&password, salt)?;
            // SAFETY: both slices have exactly KEY bytes.
            if unsafe { sodium_memcmp(derived.0.as_ptr().cast(), expected.as_ptr().cast(), KEY) }
                != 0
            {
                return Err("Дневник защищён. Проверьте пароль.".into());
            }
        } else if action == "unprotect" {
            return Err("Пароль дневника не установлен.".into());
        }
        let replacement = if action == "password" {
            let salt = random::<SALT>();
            let derived = transfer_key(&input(true)?, &salt)?;
            let mut out = Secret(Vec::with_capacity(SALT + KEY));
            out.0.extend_from_slice(&salt);
            out.0.extend_from_slice(&derived.0);
            Some(out)
        } else {
            None
        };
        Ok(Self {
            previous,
            replacement,
        })
    }

    pub(super) fn commit(self, dir: &Path, action: &str) -> Result<Option<String>> {
        if current(dir)?.as_ref().map(|s| &s.0) != self.previous.as_ref().map(|s| &s.0) {
            return Err("Защита дневника изменилась. Повторите команду.".into());
        }
        let path = dir.join("diary.guard");
        if let Some(record) = self.replacement {
            write(&path, &record.0, self.previous.is_some())?;
            return Ok(Some("Пароль дневника установлен.".into()));
        }
        if action == "unprotect" {
            fs::remove_file(path).map_err(|_| IO)?;
            return Ok(Some("Пароль дневника снят.".into()));
        }
        Ok(None)
    }
}
