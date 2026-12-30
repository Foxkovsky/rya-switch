//! Explicit records only. No background collection or clipboard monitoring.
mod access;
mod history;
mod journal;
mod viewer;
use crate::config::{self, Config};
pub(crate) use history::{
    history_memory, history_snapshot, init_history_memory, is_history_host, reset_history_memory,
};
use std::fs::{self, File};
use std::io::{self, IsTerminal, Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::{Path, PathBuf};
pub(crate) use viewer::{Diary, DiaryRevision};

type Result<T> = std::result::Result<T, String>;
const MAX: usize = 4 * 1024 * 1024;
const LINE: usize = 16 * 1024;
const KEY: usize = 32;
const NONCE: usize = 24;
const TAG: usize = 16;
const SALT: usize = 16;
const VERSION: &[u8] = b"LS-DIARY\x01";
const BAD: &str = "Повреждён файл записей или неверен ключ. Данные не заменены.";
const IO: &str = "Не удалось открыть или сохранить записи. Проверьте путь и права доступа.";

#[link(name = "libsodium.so.23", kind = "dylib", modifiers = "+verbatim")]
unsafe extern "C" {
    fn sodium_init() -> i32;
    fn sodium_memzero(p: *mut libc::c_void, count: usize);
    fn randombytes_buf(p: *mut libc::c_void, count: usize);
    fn crypto_secretbox_easy(
        out: *mut u8,
        input: *const u8,
        len: u64,
        nonce: *const u8,
        key: *const u8,
    ) -> i32;
    fn crypto_secretbox_open_easy(
        out: *mut u8,
        input: *const u8,
        len: u64,
        nonce: *const u8,
        key: *const u8,
    ) -> i32;
    fn crypto_pwhash(
        out: *mut u8,
        len: u64,
        pass: *const libc::c_char,
        pass_len: u64,
        salt: *const u8,
        ops: u64,
        memory: usize,
        algorithm: i32,
    ) -> i32;
    fn crypto_pwhash_alg_argon2id13() -> i32;
}

struct Secret(Vec<u8>);
impl Drop for Secret {
    fn drop(&mut self) {
        // SAFETY: this allocation is exclusively owned until Drop returns.
        unsafe {
            sodium_memzero(self.0.as_mut_ptr().cast(), self.0.capacity());
        }
    }
}

fn random<const N: usize>() -> [u8; N] {
    let mut buf = [0; N];
    // SAFETY: sodium_init succeeded and buf has N writable bytes.
    unsafe { randombytes_buf(buf.as_mut_ptr().cast(), N) };
    buf
}

// The portable format freezes the Argon2id parameters. Never accept cost
// settings from the source file. Passwords are never passed as process arguments.
fn transfer_key(password: &Secret, salt: &[u8]) -> Result<Secret> {
    if salt.len() != SALT {
        return Err(BAD.into());
    }
    let mut key = Secret(vec![0; KEY]);
    // SAFETY: key and salt have the required lengths; pass_len counts bytes.
    let rc = unsafe {
        crypto_pwhash(
            key.0.as_mut_ptr(),
            KEY as u64,
            password.0.as_ptr().cast(),
            password.0.len() as u64,
            salt.as_ptr(),
            3,
            64 * 1024 * 1024,
            crypto_pwhash_alg_argon2id13(),
        )
    };
    if rc != 0 {
        return Err("Недостаточно памяти для защиты дневника.".into());
    }
    Ok(key)
}

fn seal(data: &Secret, key: &Secret) -> Result<Vec<u8>> {
    if key.0.len() != KEY {
        return Err(BAD.into());
    }
    let mut out = vec![0; NONCE + TAG + data.0.len()];
    let (nonce, body) = out.split_at_mut(NONCE);
    nonce.copy_from_slice(&random::<NONCE>());
    // SAFETY: tag space is reserved and buffers do not overlap.
    let rc = unsafe {
        crypto_secretbox_easy(
            body.as_mut_ptr(),
            data.0.as_ptr(),
            data.0.len() as u64,
            nonce.as_ptr(),
            key.0.as_ptr(),
        )
    };
    if rc != 0 {
        return Err(BAD.into());
    }
    Ok(out)
}

fn unseal(bytes: &[u8], key: &Secret, diary: bool) -> Result<Secret> {
    if key.0.len() != KEY || !(NONCE + TAG + 1..=MAX + NONCE + TAG).contains(&bytes.len()) {
        return Err(BAD.into());
    }
    let (nonce, body) = bytes.split_at(NONCE);
    let mut plain = Secret(vec![0; body.len() - TAG]);
    // SAFETY: checked lengths guarantee room for the entire authenticated result.
    let rc = unsafe {
        crypto_secretbox_open_easy(
            plain.0.as_mut_ptr(),
            body.as_ptr(),
            body.len() as u64,
            nonce.as_ptr(),
            key.0.as_ptr(),
        )
    };
    if rc != 0 {
        return Err(BAD.into());
    }
    let text = std::str::from_utf8(&plain.0).map_err(|_| BAD)?;
    if !text.ends_with('\n')
        || !text
            .split_terminator('\n')
            .all(if diary { journal::valid } else { valid_line })
    {
        return Err(BAD.into());
    }
    Ok(plain)
}

fn valid_line(s: &str) -> bool {
    !s.trim().is_empty() && s.len() <= LINE && !s.chars().any(char::is_control)
}

fn input(password: bool) -> Result<Secret> {
    if io::stdin().is_terminal() {
        if !password {
            return Err("Передайте тестовую строку через канал stdin.".into());
        }
        return Err(
            "Передайте пароль через канал stdin, чтобы он не отображался на экране.".into(),
        );
    }
    let limit = if password { 1024 } else { LINE };
    let mut data = Secret(Vec::with_capacity(limit + 4));
    io::stdin()
        .lock()
        .take((limit + 3) as u64)
        .read_to_end(&mut data.0)
        .map_err(|_| IO)?;
    if data.0.last() == Some(&b'\n') {
        data.0.pop();
        if data.0.last() == Some(&b'\r') {
            data.0.pop();
        }
    }
    if (!std::str::from_utf8(&data.0).is_ok_and(valid_line))
        || data.0.len() > limit
        || (password && data.0.len() < 12)
    {
        return Err(if password {
            "Нужна одна строка пароля в UTF-8 длиной от 12 до 1024 байт."
        } else {
            "Передайте одну непустую тестовую строку в UTF-8 до 16 КиБ."
        }
        .into());
    }
    if !password {
        data.0.push(b'\n');
    }
    Ok(data)
}

fn read(path: &Path, local: bool, max: usize) -> Result<Option<Secret>> {
    let file = match File::options()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
    {
        Ok(f) => f,
        Err(e) if e.kind() == io::ErrorKind::NotFound => return Ok(None),
        Err(_) => return Err(IO.into()),
    };
    let meta = file.metadata().map_err(|_| IO)?;
    if !meta.is_file() || meta.len() > max as u64 || (local && !private_file(&meta)) {
        return Err(IO.into());
    }
    let mut data = Secret(Vec::with_capacity(meta.len() as usize + 1));
    file.take(max as u64 + 1)
        .read_to_end(&mut data.0)
        .map_err(|_| IO)?;
    if data.0.len() > max {
        return Err(BAD.into());
    }
    Ok(Some(data))
}

// Keys, local data and transfer files appear only after a complete write.
// Hard-link creation fails atomically if an export destination already exists.
fn write(path: &Path, bytes: &[u8], replace: bool) -> Result<()> {
    if path.file_name().is_none() {
        return Err(IO.into());
    }
    let tmp = path.with_file_name(format!(
        ".records-{:016x}.tmp",
        u64::from_ne_bytes(random())
    ));
    let mut file = File::options()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)
        .map_err(|_| IO)?;
    let result = file
        .write_all(bytes)
        .and_then(|_| file.sync_all())
        .and_then(|_| {
            if replace {
                fs::rename(&tmp, path)
            } else {
                fs::hard_link(&tmp, path)
            }
        });
    let _ = fs::remove_file(tmp);
    result.map_err(|_| "Не удалось сохранить записи. Для экспорта укажите новый файл.".into())
}

fn directory(path: &Path) -> Result<()> {
    if let Err(e) = fs::DirBuilder::new().mode(0o700).create(path)
        && e.kind() != io::ErrorKind::AlreadyExists
    {
        return Err(IO.into());
    }
    private_directory(path)
}

fn private_directory(path: &Path) -> Result<()> {
    let meta = path.symlink_metadata().map_err(|_| IO)?;
    if !meta.is_dir() || meta.mode() & 0o077 != 0 || meta.uid() != unsafe { libc::geteuid() } {
        return Err("Требуется личный каталог записей с правами 0700.".into());
    }
    Ok(())
}

fn private_file(meta: &fs::Metadata) -> bool {
    meta.is_file()
        && meta.nlink() == 1
        && meta.mode() & 0o077 == 0
        && meta.uid() == unsafe { libc::geteuid() }
}

fn profile() -> Result<PathBuf> {
    let root = config::storage_dir()?;
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&root)
        .map_err(|_| IO)?;
    directory(&root)?;
    directory(&root.join("records"))?;
    Ok(root)
}

fn allow_add(cfg: &Config, name: &str) -> Result<()> {
    if !cfg.enabled(name) {
        return Err("Сначала явно разрешите запись командой enable.".into());
    }
    if name == "history" && !cfg.enabled("history-persist") {
        return Err("Сохранение на диск отключено. Требуется set history-persist true.".into());
    }
    Ok(())
}

pub fn command(args: &[String]) -> Result<String> {
    command_with_line(args, None, None, None)
}

pub(crate) fn clear_history(snapshot: &history::HistorySnapshot) -> Result<String> {
    command_with_line(
        &["history".into(), "clear".into()],
        None,
        Some(snapshot),
        None,
    )
}

pub(crate) fn add_history_selection(value: &str, persist: bool) -> Result<String> {
    if !valid_line(value) {
        return Err("Выделите одну непустую строку без управляющих символов.".into());
    }
    // Bind the write to exactly the storage mode shown in the confirmation.
    // Never upgrade an in-memory selection to a disk write after a mode change.
    if !persist {
        return history::add_volatile(value);
    }
    let mut line = Secret(Vec::with_capacity(value.len() + 1));
    line.0.extend_from_slice(value.as_bytes());
    line.0.push(b'\n');
    command_with_line(&["history".into(), "add".into()], Some(line), None, None)
}

struct Consent<'a> {
    cfg: &'a Config,
    automatic: bool,
    still_current: &'a dyn Fn() -> bool,
}

pub(crate) fn add_diary_copy(
    value: &str,
    group: u64,
    automatic: bool,
    cfg: &Config,
    still_current: &dyn Fn() -> bool,
) -> Result<String> {
    let source = std::env::var("LAYOUT_SWITCHER_EDITOR").map_err(|_| "Неизвестный редактор.")?;
    let row = journal::dated(value, &source, group)?;
    let consent = Consent {
        cfg,
        automatic,
        still_current,
    };
    command_with_line(
        &["diary".into(), "add".into()],
        Some(row),
        None,
        Some(consent),
    )
}

fn records_lock(root: &Path, editor: bool) -> Result<File> {
    private_directory(root)?;
    let lock = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(root.join("config.lock"))
        .map_err(|_| IO)?;
    if !private_file(&lock.metadata().map_err(|_| IO)?) {
        return Err(IO.into());
    }
    if editor || is_history_host() {
        lock.try_lock()
            .map_err(|_| "Хранилище занято. Повторите команду.")?;
    } else {
        lock.lock().map_err(|_| IO)?;
    }
    // Both stdin and a competing writer can delay reaching this point.
    private_directory(root)?;
    private_directory(&root.join("records"))?;
    Ok(lock)
}

fn load_records(name: &str, dir: &Path, cfg: &Config) -> Result<(Option<Secret>, Secret)> {
    let data_path = dir.join(format!("{name}.bin"));
    let key_path = dir.join(format!("{name}.key"));
    let key = read(&key_path, true, KEY)?;
    let mut records = match read(&data_path, true, MAX + NONCE + TAG)? {
        None => Secret(Vec::new()),
        Some(cipher) => unseal(&cipher.0, key.as_ref().ok_or(BAD)?, name == "diary")?,
    };
    if name == "diary"
        && let Some(kept) = journal::expire(&records, cfg)?
    {
        if kept.0.is_empty() {
            fs::remove_file(&data_path).map_err(|_| IO)?;
        } else {
            write(&data_path, &seal(&kept, key.as_ref().ok_or(BAD)?)?, true)?;
        }
        records = kept;
    }
    Ok((key, records))
}

fn command_with_line(
    args: &[String],
    supplied: Option<Secret>,
    snapshot: Option<&history::HistorySnapshot>,
    consent: Option<Consent<'_>>,
) -> Result<String> {
    let editor = supplied.is_some() || snapshot.is_some();
    let words: Vec<_> = args.iter().map(String::as_str).collect();
    let [name @ ("diary" | "history"), action, rest @ ..] = words.as_slice() else {
        return Err("Укажите хранилище и действие.".into());
    };
    let (name, action) = (*name, *action);
    let transfer =
        match (name, action, rest) {
            (_, "enable" | "disable", []) => {
                let enabled = (action == "enable").to_string();
                return config::command(&["set".into(), name.into(), enabled]);
            }
            (_, "add" | "clear" | "status", []) | ("history", "get", [_]) => None,
            ("diary", "reset", ["--confirm"]) => return viewer::reset(None),
            ("diary", "reset", _) => return Err(
                "Полный сброс удалит дневник и пароль. Подтвердите командой diary reset --confirm."
                    .into(),
            ),
            ("diary", "delete", [_, "--confirm"] | [_, _, "--confirm"])
                if !rest[..rest.len() - 1].iter().any(|d| d.starts_with("--")) =>
            {
                None
            }
            ("diary", "delete", _) => {
                return Err("Нужны дата или период по UTC и подтверждение --confirm.".into());
            }
            ("diary", "password" | "unprotect", []) => None,
            ("diary", "get", [_]) | ("diary", "list" | "find" | "rtf", _) => None,
            ("diary", "export" | "import", [path]) => Some(Path::new(path)),
            _ => {
                let usage = "Укажите status, enable, disable, clear или add.";
                return Err(format!(
                    "{usage} Для дневника также get, list, find, rtf, export и import."
                ));
            }
        };
    if unsafe { sodium_init() } < 0 {
        return Err("Не удалось запустить libsodium.".into());
    }
    if name == "history" && action != "clear" {
        let cfg = Config::load()?;
        if !cfg.enabled("history-persist") {
            if supplied.is_some() {
                return Err("Режим истории изменился. Повторите команду.".into());
            }
            return history::volatile(&cfg, action, rest);
        }
    }
    let root = profile()?;
    let dir = root.join("records");
    // Do not hold the profile lock while waiting for input or deriving keys.
    let pending = (name == "diary" && !editor && action != "status")
        .then(|| viewer::PendingCommand::begin(&root, action))
        .transpose()?;
    let add = if action == "add" {
        allow_add(&Config::load()?, name)?;
        Some(match supplied {
            Some(line) => line,
            None => input(false)?,
        })
    } else {
        None
    };
    let access = (name == "diary" && !matches!(action, "add" | "status"))
        .then(|| access::Access::prepare(&dir, action, None))
        .transpose()?;
    let query = (action == "find").then(|| input(false)).transpose()?;
    let password = transfer.map(|_| input(true)).transpose()?;
    let _guard = records_lock(&root, editor)?;
    if let Some(pending) = pending {
        pending.verify(&root)?;
    }
    if let Some(gate) = access
        && let Some(message) = gate.commit(&dir, action)?
    {
        return Ok(message);
    }
    let data_path = dir.join(format!("{name}.bin"));
    let key_path = dir.join(format!("{name}.key"));
    if action == "clear" {
        if let Some(snapshot) = snapshot {
            snapshot.reset_if_current(&dir)?;
        } else if name == "history" {
            reset_history_memory()?;
        }
        for p in [data_path, key_path] {
            if let Err(e) = fs::remove_file(p)
                && e.kind() != io::ErrorKind::NotFound
            {
                return Err(IO.into());
            }
        }
        return Ok("Записи удалены.".into());
    }
    let cfg = Config::load()?;
    // Both consent and exceptions can change after the editor's last check.
    // The profile lock spans this comparison and the encrypted write.
    if let Some(consent) = consent
        && (consent.cfg != &cfg
            || !cfg.enabled("diary")
            || consent.automatic && !cfg.enabled("diary-on-copy")
            || !(consent.still_current)())
    {
        return Err("Настройки дневника изменились. Запись отменена.".into());
    }
    let (key, mut records) = load_records(name, &dir, &cfg)?;
    if name == "diary" {
        if action == "delete" {
            let found = journal::Matches::select(&records, &rest[..rest.len() - 1], None)?;
            return viewer::delete(&dir, &records, &found);
        }
        if matches!(action, "list" | "get" | "find" | "rtf") {
            return journal::show(&records, action, rest, query.as_ref());
        }
    }
    if let ("history", "get", [index]) = (name, action, rest) {
        allow_add(&cfg, name)?;
        let n = index
            .parse::<usize>()
            .ok()
            .filter(|v| (1..=30).contains(v))
            .ok_or("Укажите номер от 1 до 30.")?;
        let text = std::str::from_utf8(&records.0).map_err(|_| BAD)?;
        return text
            .lines()
            .rev()
            .nth(n - 1)
            .map(str::to_owned)
            .ok_or_else(|| "Такой записи нет.".into());
    }
    if action == "status" {
        let count = records.0.iter().filter(|&&b| b == b'\n').count();
        return Ok(
            serde_json::json!({"enabled":cfg.enabled(name),"entries":count,
            "automatic":name=="diary" && cfg.enabled("diary") && cfg.enabled("diary-on-copy"),
            "protected":name=="diary" && access::protected(&dir)?,"persist":name=="diary" || cfg.enabled("history-persist")})
            .to_string(),
        );
    }
    let next = if let (Some(path), Some(pass)) = (transfer, password) {
        if action == "export" {
            if records.0.is_empty() {
                return Err("Дневник пуст.".into());
            }
            let salt = random::<SALT>();
            let mut out = VERSION.to_vec();
            out.extend_from_slice(&salt);
            out.extend(seal(&records, &transfer_key(&pass, &salt)?)?);
            write(path, &out, false)?;
            return Ok("Дневник экспортирован с защитой паролем.".into());
        }
        let bytes = read(path, false, MAX + VERSION.len() + SALT + NONCE + TAG)?.ok_or(IO)?;
        let archive = bytes.0.strip_prefix(VERSION).ok_or(BAD)?;
        let (salt, cipher) = archive.split_at_checked(SALT).ok_or(BAD)?;
        let imported = unseal(cipher, &transfer_key(&pass, salt)?, true)?;
        let filtered = journal::expire(&imported, &cfg)?.unwrap_or(imported);
        if filtered.0.is_empty() {
            return Err("Все записи старше срока хранения.".into());
        }
        filtered
    } else {
        allow_add(&cfg, name)?;
        let data = add.ok_or(BAD)?;
        if name == "diary" {
            let raw = std::str::from_utf8(&data.0)
                .map_err(|_| BAD)?
                .strip_suffix('\n')
                .ok_or(BAD)?;
            if raw.contains('\t') {
                if !journal::valid(raw) {
                    return Err(BAD.into());
                }
                data
            } else {
                journal::dated(raw, "cli", 0)?
            }
        } else {
            data
        }
    };
    if name == "history" && records.0.iter().filter(|&&b| b == b'\n').count() >= 30 {
        let end = records.0.iter().position(|&b| b == b'\n').ok_or(BAD)?;
        records.0.drain(..=end);
    }
    if records.0.len() + next.0.len() > MAX {
        return Err("Лимит записей 4 МиБ. Данные сохранены без изменений.".into());
    }
    let mut combined = Secret(Vec::with_capacity(records.0.len() + next.0.len()));
    combined.0.extend_from_slice(&records.0);
    combined.0.extend_from_slice(&next.0);
    let key = if let Some(key) = key {
        key
    } else {
        let mut key = Secret(vec![0; KEY]);
        unsafe { randombytes_buf(key.0.as_mut_ptr().cast(), KEY) };
        write(&key_path, &key.0, false)?;
        key
    };
    write(&data_path, &seal(&combined, &key)?, true)?;
    Ok("Записи сохранены.".into())
}
