//! Bind every GUI action to the opened diary, including its access policy.
//! Password derivation is done on a worker before acquiring the profile lock.
use super::*;

const STALE: &str = "Дневник или его защита изменились. Откройте дневник заново.";
const FILES: [&str; 3] = ["diary.bin", "diary.key", "diary.guard"];

#[derive(Eq, PartialEq)]
pub(crate) struct DiaryRevision {
    files: [Option<(u64, u64, i64, i64)>; 3],
    days: String,
}

// A reset always installs a fresh config file, even for an empty, unprotected
// diary. Pin the old inode while waiting on stdin so it cannot be reused.
pub(super) struct PendingCommand {
    config: Option<File>,
    diary: Option<DiaryRevision>,
}

impl PendingCommand {
    pub(super) fn begin(root: &Path, action: &str) -> Result<Self> {
        let config = match File::options()
            .read(true)
            .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
            .open(root.join("config.json"))
        {
            Ok(file) if file.metadata().is_ok_and(|m| m.is_file()) => Some(file),
            Err(e) if e.kind() == io::ErrorKind::NotFound => None,
            _ => return Err(IO.into()),
        };
        // An append can coexist with other appends. Clear must also work
        // on a damaged data file or a link, which it unlinks without reading.
        let diary = (!matches!(action, "add" | "clear"))
            .then(|| DiaryRevision::read(root))
            .transpose()?;
        Ok(Self { config, diary })
    }

    pub(super) fn verify(self, root: &Path) -> Result<()> {
        let unchanged = match (self.config, root.join("config.json").symlink_metadata()) {
            (None, Err(e)) => e.kind() == io::ErrorKind::NotFound,
            (Some(old), Ok(now)) => old
                .metadata()
                .is_ok_and(|m| m.dev() == now.dev() && m.ino() == now.ino()),
            _ => false,
        };
        if !unchanged {
            return Err(STALE.into());
        }
        if let Some(previous) = self.diary
            && previous != DiaryRevision::read(root)?
        {
            return Err(STALE.into());
        }
        Ok(())
    }
}

impl DiaryRevision {
    fn read(root: &Path) -> Result<Self> {
        let dir = root.join("records");
        let mut files = [None; 3];
        for (i, name) in FILES.iter().enumerate() {
            match dir.join(name).symlink_metadata() {
                Ok(m) if private_file(&m) => {
                    files[i] = Some((m.dev(), m.ino(), m.ctime(), m.ctime_nsec()));
                }
                Err(e) if e.kind() == io::ErrorKind::NotFound => (),
                _ => return Err(IO.into()),
            }
        }
        Ok(Self {
            files,
            days: Config::load()?.get("diary-days").to_owned(),
        })
    }

    pub(crate) fn snapshot() -> Result<Self> {
        let root = profile()?;
        let _lock = records_lock(&root, true)?;
        Self::read(&root)
    }

    pub(crate) fn protected(&self) -> bool {
        self.files[2].is_some()
    }

    pub(crate) fn reset(&self) -> Result<String> {
        reset(Some(self))
    }
}

// This is the only password-free reset. It never decrypts anything. Disable
// future writes first and remove the guard last, after both data and key.
pub(super) fn reset(previous: Option<&DiaryRevision>) -> Result<String> {
    let root = profile()?;
    let _lock = records_lock(&root, previous.is_some())?;
    let current = DiaryRevision::read(&root)?;
    if previous.is_some_and(|p| p != &current) {
        return Err(STALE.into());
    }
    config::disable_diary_locked(&root)?;
    let dir = root.join("records");
    for (name, file) in FILES.iter().zip(current.files) {
        if file.is_some() {
            fs::remove_file(dir.join(name)).map_err(|_| IO)?;
        }
    }
    Ok("Дневник сброшен. Записи, ключ и пароль удалены. Новая запись отключена.".into())
}

pub(super) fn delete(dir: &Path, data: &Secret, found: &journal::Matches) -> Result<String> {
    let count = found.count();
    if count == 0 {
        return Err("За выбранный период записей нет.".into());
    }
    let kept = found.without_matches(data)?;
    let path = dir.join("diary.bin");
    if kept.0.is_empty() {
        fs::remove_file(path).map_err(|_| IO)?;
    } else {
        let key = read(&dir.join("diary.key"), true, KEY)?.ok_or(BAD)?;
        write(&path, &seal(&kept, &key)?, true)?;
    }
    Ok(format!("Удалено записей — {count}."))
}

pub(crate) struct Diary {
    revision: DiaryRevision,
    data: Secret,
    found: journal::Matches,
    expires: Option<u64>,
}

impl Diary {
    pub(crate) fn open(password: String) -> Result<Self> {
        let secret = Secret(password.into_bytes());
        if unsafe { sodium_init() } < 0 {
            return Err("Не удалось запустить libsodium.".into());
        }
        let root = profile()?;
        let dir = root.join("records");
        let access = access::Access::prepare(&dir, "list", Some(secret))?;
        let _lock = records_lock(&root, true)?;
        access.commit(&dir, "list")?;
        DiaryRevision::read(&root)?;
        let cfg = Config::load()?;
        let (_, data) = load_records("diary", &dir, &cfg)?;
        let revision = DiaryRevision::read(&root)?;
        let expires = journal::next_expiry(&data, &cfg)?;
        let found = journal::Matches::select(&data, &[], None)?;
        Ok(Self {
            revision,
            data,
            found,
            expires,
        })
    }

    fn verify(&self, root: &Path) -> Result<()> {
        if self.revision != DiaryRevision::read(root)?
            || self
                .expires
                .is_some_and(|ts| !journal::now().is_ok_and(|t| t < ts))
        {
            return Err(STALE.into());
        }
        Ok(())
    }

    pub(crate) fn current(&self) -> Result<()> {
        self.verify(&profile()?)
    }

    pub(crate) fn search(&mut self, args: &[&str], query: &str) -> Result<()> {
        self.current()?;
        let found = journal::Matches::select(&self.data, args, Some(query))?;
        self.found = found;
        Ok(())
    }

    pub(crate) fn count(&self) -> usize {
        self.found.count()
    }

    pub(crate) fn period(&self) -> Option<&(String, String)> {
        self.found.period.as_ref()
    }

    pub(crate) fn item(&self, index: usize) -> Result<(String, &str)> {
        self.current()?;
        self.found.item(&self.data, index)
    }

    pub(crate) fn copy(
        &self,
        index: Option<usize>,
        put: impl FnOnce(&str) -> Result<()>,
    ) -> Result<()> {
        let root = profile()?;
        let _lock = records_lock(&root, true)?;
        self.verify(&root)?;
        if let Some(i) = index {
            put(self.found.item(&self.data, i)?.1)
        } else {
            let text = Secret(self.found.render(&self.data, false)?.into_bytes());
            put(std::str::from_utf8(&text.0).map_err(|_| BAD)?)
        }
    }

    pub(crate) fn export(&self, path: &Path) -> Result<String> {
        if !path.is_absolute()
            || !path
                .extension()
                .is_some_and(|s| s.eq_ignore_ascii_case("rtf"))
        {
            return Err("Укажите полный путь к новому файлу с расширением .rtf.".into());
        }
        let root = profile()?;
        let _lock = records_lock(&root, true)?;
        self.verify(&root)?;
        self.found.export(&self.data, path)
    }

    pub(crate) fn delete(&self) -> Result<String> {
        let root = profile()?;
        let _lock = records_lock(&root, true)?;
        self.verify(&root)?;
        delete(&root.join("records"), &self.data, &self.found)
    }
}
