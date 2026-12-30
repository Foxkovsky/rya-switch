use super::Config;
use serde::{Deserialize, Serialize};
use std::env;
use std::fs::{self, DirBuilder, File, OpenOptions};
use std::io::{self, Read, Write};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};

const CONFIG: &str = "config.json";
const MAX_BYTES: u64 = 4 * 1024 * 1024;
const AUTOSTART: &str = "layout-switcher.desktop";
const MANAGED: &str = "X-Layout-Switcher-Managed=true";
const INVALID: &str = "Некорректный формат настроек. Файл не изменён.";

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Transfer {
    version: u16,
    config: Config,
}

fn io_error(error: io::Error) -> String {
    format!("Не удалось обработать файл настроек. {error}")
}

pub fn storage_dir() -> Result<PathBuf, String> {
    let dir = match env::var_os("XDG_CONFIG_HOME").filter(|p| !p.is_empty()) {
        Some(path) => PathBuf::from(path),
        None => {
            PathBuf::from(env::var_os("HOME").ok_or("Не задан домашний каталог.")?).join(".config")
        }
    };
    if !dir.is_absolute() {
        return Err("Для каталога настроек требуется абсолютный путь.".into());
    }
    Ok(dir.join("layout-switcher"))
}

fn ensure_dir(dir: &Path) -> Result<(), String> {
    DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(dir)
        .map_err(io_error)
}

pub(super) fn lock(dir: &Path) -> Result<File, String> {
    acquire(dir, crate::records::is_history_host())
}

pub(super) fn try_lock(dir: &Path) -> Result<File, String> {
    acquire(dir, true)
}

fn acquire(dir: &Path, nonblocking: bool) -> Result<File, String> {
    ensure_dir(dir)?;
    let file = OpenOptions::new()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(dir.join("config.lock"))
        .map_err(io_error)?;
    if !file.metadata().map_err(io_error)?.is_file() {
        return Err("Некорректный файл блокировки.".into());
    }
    // A CLI writer may be waiting for this same GTK thread to acknowledge
    // a history reset. Leave the loop free to handle that request.
    if nonblocking {
        file.try_lock()
            .map_err(|_| "Настройки меняются. Повторите команду.")?;
    } else {
        file.lock().map_err(io_error)?;
    }
    Ok(file)
}

fn read(path: &Path) -> Result<Option<Vec<u8>>, String> {
    let file = match File::options()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
    {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(io_error(e)),
    };
    if !file.metadata().map_err(io_error)?.is_file() {
        return Err("Требуется обычный файл.".into());
    }
    let mut bytes = vec![];
    file.take(MAX_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(io_error)?;
    if bytes.len() as u64 > MAX_BYTES {
        return Err("Файл настроек превышает 4 МиБ.".into());
    }
    Ok(Some(bytes))
}

pub(super) fn load(dir: &Path) -> Result<Config, String> {
    decode(read(&dir.join(CONFIG))?.as_deref())
}

fn decode(bytes: Option<&[u8]>) -> Result<Config, String> {
    let Some(bytes) = bytes else {
        return Ok(Config::default());
    };
    let config: Config = serde_json::from_slice(bytes).map_err(|_| INVALID)?;
    config.validate()?;
    Ok(config)
}

/// Polling and the IBus worker keep the last validated profile. Compare
/// actual bytes, so same-length edits and invalid replacements are noticed
/// immediately, without rebuilding a dictionary on every key event.
#[derive(Default)]
pub(crate) struct ProfileChanges {
    previous: Option<Vec<u8>>,
}

impl ProfileChanges {
    pub(crate) fn poll(&mut self) -> Result<Option<Config>, String> {
        self.update(read(&storage_dir()?.join(CONFIG))?)
    }

    fn update(&mut self, current: Option<Vec<u8>>) -> Result<Option<Config>, String> {
        if self.previous == current {
            return Ok(None);
        }
        let cfg = decode(current.as_deref())?;
        self.previous = current;
        Ok(Some(cfg))
    }

    pub(crate) fn unchanged(&self) -> Result<bool, String> {
        Ok(self.previous == read(&storage_dir()?.join(CONFIG))?)
    }
}

fn encode(value: &impl Serialize) -> Result<Vec<u8>, String> {
    let mut bytes = serde_json::to_vec_pretty(value).map_err(|_| INVALID)?;
    bytes.push(b'\n');
    if bytes.len() as u64 > MAX_BYTES {
        return Err("Настройки превышают 4 МиБ.".into());
    }
    Ok(bytes)
}

// Stage data on the destination filesystem. Only rename complete, synced
// files, so readers never observe a partially written configuration.
struct Pending(PathBuf);

impl Pending {
    fn new(path: &Path, data: &[u8]) -> Result<Self, String> {
        static NEXT: AtomicU64 = AtomicU64::new(0);
        loop {
            let id = NEXT.fetch_add(1, Ordering::Relaxed);
            let name = format!(".layout-switcher-{}-{id}.tmp", std::process::id());
            let tmp = path.with_file_name(name);
            let mut file = match File::options()
                .write(true)
                .create_new(true)
                .mode(0o600)
                .open(&tmp)
            {
                Ok(f) => f,
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists => continue,
                Err(e) => return Err(io_error(e)),
            };
            let staged = Self(tmp);
            file.write_all(data)
                .and_then(|_| file.sync_all())
                .map_err(io_error)?;
            return Ok(staged);
        }
    }

    fn install(self, path: &Path) -> Result<(), String> {
        fs::rename(&self.0, path).map_err(io_error)
    }
}

impl Drop for Pending {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}

pub(super) fn export(path: &Path, config: Config) -> Result<(), String> {
    if path.file_name().is_none() {
        return Err("Укажите имя нового файла профиля.".into());
    }
    let staged = Pending::new(path, &encode(&Transfer { version: 1, config })?)?;
    // Link fails atomically on existing targets, including symlinks.
    fs::hard_link(&staged.0, path).map_err(io_error)
}

pub(super) fn import(path: &Path) -> Result<Config, String> {
    let bytes = read(path)?.ok_or("Файл профиля не найден.")?;
    let transfer: Transfer = serde_json::from_slice(&bytes).map_err(|_| INVALID)?;
    if transfer.version != 1 {
        return Err("Версия профиля не поддерживается.".into());
    }
    transfer.config.validate()?;
    Ok(transfer.config)
}

fn desktop_file(exe: &Path) -> Result<String, String> {
    let exe = exe
        .to_str()
        .filter(|s| !s.chars().any(char::is_control))
        .ok_or("Путь к приложению нельзя записать в файл автозапуска.")?;
    // The desktop file first unescapes strings, then parses Exec quoting
    // and field codes. Encode for both passes without invoking a shell.
    let mut escaped = String::new();
    for ch in exe.chars() {
        if matches!(ch, '\\' | '"' | '`' | '$') {
            escaped.push('\\');
        }
        if ch == '%' {
            escaped.push('%');
        }
        escaped.push(ch);
    }
    let quoted = escaped.replace('\\', "\\\\");
    Ok(format!(
        "[Desktop Entry]\nType=Application\nName=RЯ Switch\nExec=\"{quoted}\" --autostart\nTerminal=false\n{MANAGED}\n"
    ))
}

fn install_entry(entry: &Path, data: Option<&[u8]>) -> Result<(), String> {
    if let Some(bytes) = data {
        ensure_dir(entry.parent().ok_or("Не найден каталог автозапуска.")?)?;
        Pending::new(entry, bytes)?.install(entry)
    } else {
        match fs::remove_file(entry) {
            Err(e) if e.kind() != io::ErrorKind::NotFound => Err(io_error(e)),
            _ => Ok(()),
        }
    }
}

pub(super) fn save(dir: &Path, config: &Config, autostart: bool) -> Result<(), String> {
    let path = dir.join(CONFIG);
    let pending = Pending::new(&path, &encode(config)?)?;
    if !autostart {
        return pending.install(&path);
    }

    let entry = dir
        .parent()
        .ok_or("Не найден каталог профиля.")?
        .join("autostart")
        .join(AUTOSTART);
    let previous = read(&entry)?;
    if let Some(bytes) = previous.as_deref()
        && !String::from_utf8_lossy(bytes)
            .lines()
            .any(|line| line == MANAGED)
    {
        return Err("В каталоге автозапуска уже есть сторонняя запись RЯ Switch.".into());
    }
    let current = if config.enabled("autostart") {
        Some(desktop_file(&env::current_exe().map_err(io_error)?)?)
    } else {
        None
    };
    install_entry(&entry, current.as_deref().map(str::as_bytes))?;
    if let Err(e) = pending.install(&path) {
        if install_entry(&entry, previous.as_deref()).is_err() {
            return Err(format!("{e} Не удалось восстановить запись автозапуска."));
        }
        return Err(e);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn profile_changes_are_checked_by_content_and_never_accept_invalid_bytes() {
        let mut watcher = ProfileChanges::default();
        let first = br#"{"options":{},"lists":{"words":{"zig":"EN"}}}"#.to_vec();
        let next = br#"{"options":{},"lists":{"words":{"nim":"EN"}}}"#.to_vec();
        assert!(
            watcher
                .update(Some(first.clone()))
                .unwrap()
                .unwrap()
                .learned("zig")
        );
        assert!(watcher.update(Some(first)).unwrap().is_none());
        for _ in 0..2 {
            assert!(watcher.update(Some(b"broken".to_vec())).is_err());
        }
        assert!(watcher.update(Some(next)).unwrap().unwrap().learned("nim"));
        assert_eq!(watcher.update(None).unwrap(), Some(Config::default()));
    }

    #[test]
    fn desktop_command_quotes_both_levels_and_rejects_control_characters() {
        let path = Path::new(r#"/Каталог с пробелами/100% "$word`\app"#);
        let entry = desktop_file(path).unwrap();
        assert!(entry.lines().any(|line| line == "Name=RЯ Switch"));
        assert!(
            entry
                .lines()
                .any(|line| line == "X-Layout-Switcher-Managed=true")
        );
        let exec = entry
            .lines()
            .find(|line| line.starts_with("Exec="))
            .unwrap();
        assert_eq!(
            exec,
            r#"Exec="/Каталог с пробелами/100%% \\"\\$word\\`\\\\app" --autostart"#
        );
        assert!(desktop_file(Path::new("/bad\nname")).is_err());
    }
}
