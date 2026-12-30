//! Read APT's existing local cache. No refresh, install, privilege escalation or remote API.
use crate::config::Config;
use std::process::{Command, Stdio};

const PACKAGE: &str = "layout-switcher";

pub fn updates(cfg: &Config) -> Result<String, String> {
    let source = Command::new("timeout")
        .env_clear()
        .env("LC_ALL", "C")
        .env(
            "PATH",
            std::env::var_os("PATH").unwrap_or_else(|| "/usr/bin:/bin".into()),
        )
        .args(["-k", "1", "8", "apt-cache", "policy", PACKAGE])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
        .map_err(|_| "Для локальной проверки нужны apt-cache и timeout.")?;
    if !source.status.success() {
        return Err("Не удалось прочитать локальный кэш APT. Повторите проверку позже.".into());
    }
    let policy =
        std::str::from_utf8(&source.stdout).map_err(|_| "Не удалось прочитать ответ APT.")?;
    report(policy, env!("CARGO_PKG_VERSION"), cfg.enabled("beta"))
}

fn report(policy: &str, build: &str, beta: bool) -> Result<String, String> {
    let field = |key| {
        policy
            .lines()
            .find_map(|line| line.trim().strip_prefix(key))
            .map(str::trim)
            .filter(|s| !s.is_empty() && *s != "(none)")
    };
    let Some(candidate) = field("Candidate:") else {
        return Err("В локальном кэше APT нет доступной версии RЯ Switch.".into());
    };
    let current = field("Installed:").unwrap_or(build);
    if ![candidate, current].iter().all(|v| valid_version(v)) {
        return Err("Некорректная версия в ответе APT.".into());
    }
    if !beta && !stable(candidate) {
        return Ok(format!(
            "Текущая версия {current}. Предварительные версии отключены."
        ));
    }
    let newer = Command::new("dpkg")
        .args(["--compare-versions", candidate, "gt", current])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map_err(|_| "Для сравнения версий нужен dpkg.")?;
    match newer.code() {
        Some(0) => Ok(format!(
            "Доступно обновление через APT: {current} → {candidate}."
        )),
        Some(1) => Ok(format!(
            "Текущая версия {current}. В кэше APT нет обновлений."
        )),
        _ => Err("Не удалось сравнить версии пакетов.".into()),
    }
}

fn valid_version(v: &str) -> bool {
    v.len() <= 128
        && v.as_bytes().first().is_some_and(u8::is_ascii_digit)
        && v.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b".:~+-".contains(&b))
}

// Restrict the regular channel to numbered releases of this package, including
// Debian epochs and packaging revisions. Unknown channels require explicit opt-in.
fn stable(v: &str) -> bool {
    let release = v.split_once(':').map_or(v, |(_, v)| v);
    let numbered = |part: &str| {
        part.split('.')
            .all(|number| !number.is_empty() && number.bytes().all(|b| b.is_ascii_digit()))
    };
    let Some((upstream, revision)) = release.split_once('-') else {
        return numbered(release);
    };
    numbered(upstream)
        && (numbered(revision)
            || ["ubuntu", "mint"].iter().any(|distro| {
                revision
                    .split_once(distro)
                    .is_some_and(|(base, build)| numbered(base) && numbered(build))
            }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn compares_local_package_versions_in_debian_order() {
        assert!(stable("0.8.4-1ubuntu1.1"));
        assert!(stable("0.8.4-1mint2"));
        let policy =
            "layout-switcher:\n  Installed: 1:0.9-3\n  Candidate: 1:0.10-1\n  Version table:\n";
        assert!(
            report(policy, "0.1.0", false)
                .unwrap()
                .contains("1:0.9-3 → 1:0.10-1")
        );
        for v in ["0.9.9", "1.0.0"] {
            let p = format!("Installed: (none)\nCandidate: {v}");
            assert!(
                report(&p, "1.0.0", false)
                    .unwrap()
                    .contains("нет обновлений")
            );
        }
    }

    #[test]
    fn prereleases_require_consent() {
        for v in [
            "2.0~beta1-1",
            "2.0.0-rc.2",
            "2.0-1~exp",
            "2.0alpha3",
            "2.0.0-preview",
            "2.0-1experimental",
        ] {
            let p = format!("Candidate: {v}");
            assert!(!report(&p, "1.0", false).unwrap().contains(v));
            assert!(report(&p, "1.0", true).unwrap().contains(v));
        }
    }

    #[test]
    fn missing_package_uses_display_name() {
        assert_eq!(
            report("Candidate: (none)", "1.0", false).unwrap_err(),
            "В локальном кэше APT нет доступной версии RЯ Switch."
        );
    }

    #[test]
    fn missing_or_broken_sources_do_not_claim_up_to_date() {
        for p in [
            "",
            "Candidate: (none)",
            "Candidate: --help",
            "Candidate: bad text",
        ] {
            assert!(report(p, "1.0", true).is_err());
        }
    }
}
