//! Explicit CLI records only. No keyboard, clipboard, or automatic data source.
use crate::config::{self, Config};
use std::fs::{self, File};
use std::io::{self, IsTerminal, Read, Write};
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt};
use std::path::Path;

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

fn unseal(bytes: &[u8], key: &Secret) -> Result<Secret> {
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
    if !text.ends_with('\n') || !text.split_terminator('\n').all(valid_line) {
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
    if !meta.is_file()
        || meta.len() > max as u64
        || (local && (meta.mode() & 0o077 != 0 || meta.uid() != unsafe { libc::geteuid() }))
    {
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
    let meta = path.symlink_metadata().map_err(|_| IO)?;
    if !meta.is_dir() || meta.mode() & 0o077 != 0 || meta.uid() != unsafe { libc::geteuid() } {
        return Err("Требуется личный каталог записей с правами 0700.".into());
    }
    Ok(())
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
    let words: Vec<_> = args.iter().map(String::as_str).collect();
    let [name @ ("diary" | "history"), action, rest @ ..] = words.as_slice() else {
        return Err("Укажите хранилище и действие.".into());
    };
    let (name, action) = (*name, *action);
    let transfer = match (name, action, rest) {
        (_, "enable" | "disable", []) => {
            let enabled = (action == "enable").to_string();
            return config::command(&["set".into(), name.into(), enabled]);
        }
        (_, "add" | "clear" | "status", []) | ("history", "get", [_]) => None,
        ("diary", "export" | "import", [path]) => Some(Path::new(path)),
        _ => {
            let usage = "Укажите status, enable, disable, clear или add.";
            return Err(format!(
                "{usage} Для дневника также export ФАЙЛ и import ФАЙЛ."
            ));
        }
    };
    if unsafe { sodium_init() } < 0 {
        return Err("Не удалось запустить libsodium.".into());
    }
    let add = if action == "add" {
        allow_add(&Config::load()?, name)?;
        Some(input(false)?)
    } else {
        None
    };
    let password = transfer.map(|_| input(true)).transpose()?;
    let root = config::storage_dir()?;
    let dir = root.join("records");
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&root)
        .map_err(|_| IO)?;
    directory(&dir)?;
    let lock = File::options()
        .read(true)
        .write(true)
        .create(true)
        .truncate(false)
        .mode(0o600)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(root.join("config.lock"))
        .map_err(|_| IO)?;
    lock.lock().map_err(|_| IO)?;
    let data_path = dir.join(format!("{name}.bin"));
    let key_path = dir.join(format!("{name}.key"));
    if action == "clear" {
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
    let key = read(&key_path, true, KEY)?;
    let mut records = match read(&data_path, true, MAX + NONCE + TAG)? {
        None => Secret(Vec::new()),
        Some(cipher) => unseal(&cipher.0, key.as_ref().ok_or(BAD)?)?,
    };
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
            "automatic":false,"persist":name=="diary" || cfg.enabled("history-persist")})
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
        unseal(cipher, &transfer_key(&pass, salt)?)?
    } else {
        allow_add(&cfg, name)?;
        add.ok_or(BAD)?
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
    Ok("Записи сохранены. Автоматический сбор отсутствует.".into())
}
