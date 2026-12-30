//! Only a worker launches or waits for helpers. Typing never waits for the audio device.
use crate::config::Config;
use std::io::{Read, Seek, SeekFrom};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{OnceLock, mpsc};
use std::time::{Duration, Instant};

fn system_sample(event: &str) -> Result<&'static str, String> {
    Ok(match event {
        "auto" => "complete",
        "undo" => "bell",
        "en" => "service-login",
        "ru" => "service-logout",
        "typo" => "dialog-warning",
        "key" => "onboard-key-feedback",
        "convert" => "audio-volume-change",
        "expand" => "message",
        _ => return Err("Неизвестное звуковое событие".into()),
    })
}

fn validate_wav(mut file: impl Read + Seek, size: u64) -> Result<(), String> {
    let bad = "Ожидается непустой WAV с аудиоданными PCM";
    let mut header = [0; 12];
    file.read_exact(&mut header).map_err(|_| bad)?;
    let end = u32::from_le_bytes(header[4..8].try_into().unwrap()) as u64 + 8;
    if &header[0..4] != b"RIFF" || &header[8..] != b"WAVE" || end > size {
        return Err(bad.into());
    }
    let mut offset = 12;
    let mut frame = 0;
    // Bound the work on malformed files with many empty chunks.
    for _ in 0..256 {
        if offset + 8 > end {
            break;
        }
        file.seek(SeekFrom::Start(offset)).map_err(|_| bad)?;
        let mut chunk = [0; 8];
        file.read_exact(&mut chunk).map_err(|_| bad)?;
        let len = u32::from_le_bytes(chunk[4..8].try_into().unwrap()) as u64;
        if offset + 8 + len > end {
            break;
        }
        match &chunk[0..4] {
            b"fmt " if len >= 16 => {
                let mut fmt = [0; 16];
                file.read_exact(&mut fmt).map_err(|_| bad)?;
                let word = |i| u16::from_le_bytes([fmt[i], fmt[i + 1]]) as u64;
                let rate = u32::from_le_bytes(fmt[4..8].try_into().unwrap()) as u64;
                frame = word(12);
                if word(0) != 1
                    || !(1..=8).contains(&word(2))
                    || rate == 0
                    || !matches!(word(14), 8 | 16 | 24 | 32)
                    || frame != word(2) * word(14) / 8
                    || rate * frame != u32::from_le_bytes(fmt[8..12].try_into().unwrap()) as u64
                {
                    break;
                }
            }
            b"data" if len > 0 && frame > 0 && len.is_multiple_of(frame) => return Ok(()),
            _ => {}
        }
        offset += 8 + len + len % 2;
    }
    Err(bad.into())
}

fn sample(event: &str, choice: &str) -> Result<Option<PathBuf>, String> {
    let system = system_sample(event)?;
    match choice {
        "off" => Ok(None),
        "system" => {
            let path = PathBuf::from(format!("/usr/share/sounds/freedesktop/stereo/{system}.oga"));
            path.is_file()
                .then_some(Some(path))
                .ok_or_else(|| "Нет системной звуковой темы freedesktop".into())
        }
        path if Path::new(path).is_absolute() && Path::new(path).is_file() => {
            let file = std::fs::File::open(path).map_err(|_| "Не удалось открыть WAV")?;
            let size = file.metadata().map_err(|_| "Нет доступа к WAV")?.len();
            validate_wav(file, size)?;
            Ok(Some(path.into()))
        }
        _ => Err("Выберите существующий WAV по абсолютному пути".into()),
    }
}

fn run(mut command: Command) -> bool {
    let Ok(mut child) = command
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
    else {
        return false;
    };
    let start = Instant::now();
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return status.success(),
            Ok(None) if start.elapsed() < Duration::from_secs(8) => {
                std::thread::sleep(Duration::from_millis(25))
            }
            _ => {
                let _ = child.kill();
                let _ = child.wait();
                return false;
            }
        }
    }
}

type Job = Box<dyn FnOnce() -> Result<(), String> + Send>;
type Queue = OnceLock<Option<mpsc::SyncSender<Job>>>;

fn enqueue(queue: &'static Queue, job: Job) -> Result<(), String> {
    let sender = queue.get_or_init(|| {
        let (tx, rx) = mpsc::sync_channel::<Job>(2);
        std::thread::Builder::new()
            .name("layout-effect".into())
            .spawn(move || {
                for task in rx {
                    if let Err(message) = task() {
                        eprintln!("{message}");
                    }
                }
            })
            .ok()
            .map(|_| tx)
    });
    sender
        .as_ref()
        .ok_or("Недоступен фоновый поток")?
        .try_send(job)
        .map_err(|_| "Очередь событий занята".into())
}

static PLAYER: Queue = OnceLock::new();

pub fn play(cfg: &Config, event: &str) -> Result<(), String> {
    if !cfg.enabled("sounds") {
        return Ok(());
    }
    system_sample(event)?;
    let field = format!("sound-{event}");
    let choice = cfg.get(&field);
    if choice == "off" {
        return Ok(());
    }
    let (choice, event) = (choice.to_owned(), event.to_owned());
    enqueue(
        &PLAYER,
        Box::new(move || {
            // A queued key or layout sound may outlive its setting.
            if Config::load().is_ok_and(|c| c.enabled("sounds") && c.get(&field) == choice) {
                playback(sample(&event, &choice)?)?;
            }
            Ok(())
        }),
    )
}

fn playback(path: Option<PathBuf>) -> Result<(), String> {
    let Some(path) = path else {
        return Ok(());
    };
    let program = ["/usr/bin/paplay", "/usr/bin/pw-play"]
        .into_iter()
        .find(|cmd| Path::new(cmd).is_file())
        .ok_or("Нужен paplay или pw-play")?;
    let mut player = Command::new(program);
    player.arg(path);
    if run(player) {
        Ok(())
    } else {
        Err("Не удалось воспроизвести сигнал. Проверьте файл и звуковое устройство.".into())
    }
}

/// The CLI or the GUI's dedicated worker waits for the result of a preview.
pub fn preview_cli(cfg: &Config, event: &str) -> Result<(), String> {
    playback(sample(event, cfg.get(&format!("sound-{event}")))?)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn verify_pcm_without_playback() {
        let wav = b"RIFF\x26\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0\x40\x1f\0\0\x80\x3e\0\0\x02\0\x10\0data\x02\0\0\0\0\0";
        let valid = |b: &[u8]| validate_wav(std::io::Cursor::new(b), b.len() as u64).is_ok();
        assert!(valid(wav));
        for n in 0..wav.len() {
            assert!(!valid(&wav[..n]));
        }
        for pos in [0, 8, 12, 20, 32, 34, 36, 40] {
            let mut corrupted = *wav;
            corrupted[pos] = 0xff;
            assert!(!valid(&corrupted));
        }
    }
    #[test]
    fn disabled_and_bad_samples() {
        assert_eq!(sample("key", "off"), Ok(None));
        assert!(sample("auto", "missing.wav").is_err());
        assert!(sample("auto", "/dev/zero").is_err());
        assert!(sample("unknown", "system").is_err());
    }
}
