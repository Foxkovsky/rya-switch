//! Launch selected integrations with a sibling, packaged adapter.
use crate::{bridge, ipc};
use serde::Deserialize;
use serde_json::{Value, json};
use std::env;
use std::fs;
use std::io::{self, Read, Write};
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::process::CommandExt;
use std::path::PathBuf;
use std::process::Command;

const HOST: &str = "org.layout_switcher.firefox";
const ADDON: &str = "layout-switcher@layout-switcher.local";

fn executable() -> Result<PathBuf, String> {
    env::current_exe().map_err(|e| e.to_string())
}

fn home() -> Result<PathBuf, String> {
    env::var_os("HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .ok_or("Укажите абсолютный путь HOME".into())
}

fn asset(name: &str) -> Result<PathBuf, String> {
    let path = executable()?.with_file_name("integrations").join(name);
    if !path.is_file() {
        return Err(format!(
            "В комплекте нет integrations/{name}. Переустановите пакет."
        ));
    }
    Ok(path)
}

pub fn open(app: &str, paths: &[String]) -> Result<String, String> {
    let binary = executable()?;
    let mut child;
    match (app, paths) {
        ("velocitty", []) => {
            child = Command::new("velocitty");
            child
                .args([
                    "--new-window",
                    "--title",
                    "Layout Switcher · Bash",
                    "--",
                    "/usr/bin/env",
                    "-u",
                    "BASH_ENV",
                    "INPUTRC=/dev/null",
                    "HISTFILE=/dev/null",
                ])
                .arg(format!("LAYOUT_SWITCHER_BIN={}", binary.display()))
                .args(["/bin/bash", "--noprofile", "--rcfile"])
                .arg(asset("terminal.bash")?)
                .arg("-i");
        }
        ("writer" | "code", [file]) => {
            let path = fs::canonicalize(file).map_err(|e| e.to_string())?;
            let ext = if app == "code" { "txt" } else { "odt" };
            if !path.is_file() || path.extension().and_then(|s| s.to_str()) != Some(ext) {
                return Err(format!("Укажите существующий файл .{ext}"));
            }
            if app == "writer" {
                child = Command::new("/usr/bin/python3");
                child.args(["-I", "-B"]).arg(asset("writer.py")?);
            } else {
                let profile = env::var_os("XDG_DATA_HOME")
                    .map(PathBuf::from)
                    .filter(|p| p.is_absolute())
                    .unwrap_or(home()?.join(".local/share"))
                    .join("layout-switcher/code");
                let parent = profile.with_file_name("code-extensions");
                fs::create_dir_all(&parent).map_err(|e| e.to_string())?;
                let folder = parent.join("code");
                let target = asset("code/package.json")?.parent().unwrap().to_path_buf();
                if !folder.is_symlink() {
                    std::os::unix::fs::symlink(&target, &folder).map_err(|e| e.to_string())?;
                }
                if folder.read_link().ok().as_ref() != Some(&target) {
                    return Err(format!("Проверьте ссылку {}", folder.display()));
                }
                child = Command::new("/usr/share/code/code");
                if env::var("LIBGL_ALWAYS_SOFTWARE").as_deref() == Ok("1") {
                    child.arg("--disable-gpu");
                }
                child
                    .env_remove("VSCODE_IPC_HOOK_CLI")
                    .env_remove("VSCODE_PORTABLE")
                    .env_remove("VSCODE_APPDATA")
                    .env_remove("ELECTRON_RUN_AS_NODE")
                    .args(["--new-window", "--skip-welcome", "--skip-release-notes"])
                    .arg(format!("--user-data-dir={}", profile.display()))
                    .arg(format!("--extensions-dir={}", parent.display()))
                    .arg(if env::var_os("WAYLAND_DISPLAY").is_some() {
                        "--ozone-platform=wayland"
                    } else {
                        "--ozone-platform=x11"
                    });
            }
            child.arg(path).env("LAYOUT_SWITCHER_BIN", binary);
        }
        _ => {
            return Err(
                "Ожидается open velocitty, open writer ФАЙЛ.odt или open code ФАЙЛ.txt".into(),
            );
        }
    }
    ipc::start("start")?;
    Err(child.exec().to_string())
}

pub fn firefox(action: &str) -> Result<String, String> {
    let folder = home()?.join(".mozilla");
    if !folder.is_dir() {
        return Err("Запустите Firefox с обычным профилем перед подключением.".into());
    }
    let hosts = folder.join("native-messaging-hosts");
    let path = hosts.join(format!("{HOST}.json"));
    let manifest = json!({"name":HOST,"description":"Layout Switcher","type":"stdio",
                          "path":executable()?,"allowed_extensions":[ADDON]})
    .to_string();
    let exists = path.try_exists().map_err(|e| e.to_string())?;
    if hosts.is_symlink()
        || path.is_symlink()
        || (exists && fs::read_to_string(&path).ok().as_ref() != Some(&manifest))
    {
        return Err(format!(
            "Обнаружена чужая регистрация или ссылка. Проверьте {}",
            path.display()
        ));
    }
    match action {
        "prepare" => {
            let addon = asset("firefox/manifest.json")?;
            if !exists {
                fs::create_dir_all(&hosts).map_err(|e| e.to_string())?;
                let mut file = fs::OpenOptions::new()
                    .create_new(true)
                    .write(true)
                    .mode(0o600)
                    .open(&path)
                    .map_err(|e| e.to_string())?;
                file.write_all(manifest.as_bytes())
                    .map_err(|e| e.to_string())?;
            }
            Ok(format!(
                "Для временной загрузки в about:debugging#/runtime/this-firefox выберите {}\nЗапустите layout-switcher start. В нужном многострочном поле нажмите Alt+Shift+Y.",
                addon.display()
            ))
        }
        "remove" => {
            if exists {
                fs::remove_file(path).map_err(|e| e.to_string())?;
            }
            Ok("Подключение Firefox отключено.".into())
        }
        _ => Err("Ожидается firefox prepare или firefox remove".into()),
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Message {
    action: String,
    request: Value,
}

fn receive(mut input: impl Read) -> Option<Value> {
    let mut header = [0; 4];
    input.read_exact(&mut header).ok()?;
    let len = u32::from_ne_bytes(header) as usize;
    if !(1..=16384).contains(&len) {
        return None;
    }
    let mut body = vec![0; len];
    input.read_exact(&mut body).ok()?;
    let msg: Message = serde_json::from_slice(&body).ok()?;
    Some(bridge::dispatch(
        "firefox",
        &msg.action,
        &serde_json::to_vec(&msg.request).ok()?,
    ))
}

pub fn native(manifest: &str, addon: &str) -> bool {
    addon == ADDON && manifest.ends_with(&format!("/{HOST}.json")) && manifest.starts_with('/')
}

pub fn reply() -> Result<String, String> {
    let response = receive(io::stdin().lock())
        .unwrap_or_else(|| json!({"ok":false}))
        .to_string();
    let mut out = io::stdout().lock();
    out.write_all(&(response.len() as u32).to_ne_bytes())
        .and_then(|_| out.write_all(response.as_bytes()))
        .and_then(|_| out.flush())
        .map_err(|e| e.to_string())?;
    Ok(String::new())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn native_messages_require_a_complete_bounded_frame() {
        for size in [0u32, 1, 16384, 16385, u32::MAX] {
            assert!(receive(&size.to_ne_bytes()[..]).is_none());
        }
        assert!(!native("/tmp/org.layout_switcher.firefox.json", "other"));
    }
}
