//! Explicit text operations. No clipboard access or background recognition.
use crate::config::Config;

pub fn change_case(mode: &str, s: &str) -> Result<String, String> {
    match mode {
        "upper" => Ok(s.to_uppercase()),
        "lower" => Ok(s.to_lowercase()),
        "invert" => Ok(s.chars().fold(String::new(), |mut out, ch| {
            if ch.is_uppercase() {
                out.extend(ch.to_lowercase())
            } else {
                out.extend(ch.to_uppercase())
            }
            out
        })),
        _ => Err("Укажите invert, upper или lower.".into()),
    }
}

const CYR: &str = "абвгдеёжзийклмнопрстуфхцчшщъыьэюя";
const LAT: [&str; 33] = [
    "a", "b", "v", "g", "d", "e", "yo", "zh", "z", "i", "j", "k", "l", "m", "n", "o", "p", "r",
    "s", "t", "u", "f", "kh", "ts", "ch", "sh", "shch", "''", "y", "'", "eh", "yu", "ya",
];
pub fn unambiguous(cfg: &Config) -> bool {
    let custom = cfg.lists.get("translit");
    let mut keys = std::collections::BTreeSet::new();
    CYR.chars().zip(LAT).all(|(ch, lat)| {
        keys.insert(
            custom
                .and_then(|m| m.get(&ch.to_string()))
                .map_or(lat, String::as_str),
        )
    })
}

pub fn translit(cfg: &Config, text: &str, source: &str) -> String {
    let custom = cfg.lists.get("translit");
    let mut pairs = CYR
        .chars()
        .zip(LAT)
        .map(|(ch, lat)| {
            let user = custom.and_then(|m| m.get(&ch.to_string()));
            (ch, user.map_or(lat, String::as_str), user.is_some())
        })
        .collect::<Vec<_>>();
    pairs.sort_by_key(|(_, lat, user)| std::cmp::Reverse((lat.len(), *user)));
    let mut out = String::with_capacity(text.len());
    let mut rest = text;
    while let Some(c) = rest.chars().next() {
        if source == "EN" {
            if let Some((ru, en, _)) = pairs.iter().find(|(_, en, _)| {
                rest.get(..en.len())
                    .is_some_and(|s| s.eq_ignore_ascii_case(en))
            }) {
                if c.is_uppercase() {
                    out.extend(ru.to_uppercase())
                } else {
                    out.push(*ru)
                }
                rest = &rest[en.len()..];
                continue;
            }
        } else if let Some((_, en, _)) = pairs
            .iter()
            .find(|(ru, _, _)| c.to_lowercase().next() == Some(*ru))
        {
            if c.is_uppercase() {
                let mut letters = en.chars();
                out.extend(letters.next().unwrap().to_uppercase());
                out.push_str(letters.as_str());
            } else {
                out.push_str(en)
            }
            rest = &rest[c.len_utf8()..];
            continue;
        }
        out.push(c);
        rest = &rest[c.len_utf8()..];
    }
    out
}
fn noun(n: u64, forms: [&str; 3]) -> &str {
    forms[match (n % 100, n % 10) {
        (11..=14, _) => 2,
        (_, 1) => 0,
        (_, 2..=4) => 1,
        _ => 2,
    }]
}
fn spell(n: u64) -> String {
    let scales = [
        ["", "", ""],
        ["тысяча", "тысячи", "тысяч"],
        ["миллион", "миллиона", "миллионов"],
        ["миллиард", "миллиарда", "миллиардов"],
        ["триллион", "триллиона", "триллионов"],
    ];
    let mut words = vec![];
    for (i, &forms) in scales.iter().enumerate().rev() {
        let group = (n / 1000u64.pow(i as u32)) % 1000;
        if group == 0 {
            continue;
        }
        let (h, d, u) = (
            (group / 100) as usize,
            (group % 100) as usize,
            (group % 10) as usize,
        );
        if h > 0 {
            words.push(
                [
                    "",
                    "сто",
                    "двести",
                    "триста",
                    "четыреста",
                    "пятьсот",
                    "шестьсот",
                    "семьсот",
                    "восемьсот",
                    "девятьсот",
                ][h],
            )
        }
        if (10..20).contains(&d) {
            words.push(
                [
                    "десять",
                    "одиннадцать",
                    "двенадцать",
                    "тринадцать",
                    "четырнадцать",
                    "пятнадцать",
                    "шестнадцать",
                    "семнадцать",
                    "восемнадцать",
                    "девятнадцать",
                ][u],
            );
        } else {
            if d >= 20 {
                words.push(
                    [
                        "",
                        "",
                        "двадцать",
                        "тридцать",
                        "сорок",
                        "пятьдесят",
                        "шестьдесят",
                        "семьдесят",
                        "восемьдесят",
                        "девяносто",
                    ][d / 10],
                )
            }
            if u != 0 {
                words.push(match (i, u) {
                    (1, 1) => "одна",
                    (1, 2) => "две",
                    _ => [
                        "",
                        "один",
                        "два",
                        "три",
                        "четыре",
                        "пять",
                        "шесть",
                        "семь",
                        "восемь",
                        "девять",
                    ][u],
                })
            }
        }
        if i != 0 {
            words.push(noun(group, forms))
        }
    }
    if words.is_empty() {
        return "Ноль".into();
    }
    let line = words.join(" ");
    let mut chars = line.chars();
    format!("{}{}", chars.next().unwrap().to_uppercase(), chars.as_str())
}
pub fn words(input: &str) -> Result<String, String> {
    let error = "Выделите целое от 0 до 999999999999999 или сумму вида 21,05 либо 21-05.";
    let (main, fraction) = input
        .split_once([',', '-'])
        .map_or((input, None), |(a, b)| (a, Some(b)));
    if main.len() > 15
        || main.is_empty()
        || main.len() > 1 && main.starts_with('0')
        || !main.bytes().all(|b| b.is_ascii_digit())
    {
        return Err(error.into());
    }
    let n = main.parse::<u64>().map_err(|_| error)?;
    let Some(fraction) = fraction else {
        return Ok(spell(n));
    };
    if fraction.len() != 2 || !fraction.bytes().all(|b| b.is_ascii_digit()) {
        return Err(error.into());
    }
    let pennies = fraction.parse::<u64>().map_err(|_| error)?;
    Ok(format!(
        "{} {} {fraction} {}",
        spell(n),
        noun(n, ["рубль", "рубля", "рублей"]),
        noun(pennies, ["копейка", "копейки", "копеек"])
    ))
}

pub fn lines(text: &str) -> Result<String, String> {
    if text.is_empty() {
        return Err("Пустая строка.".into());
    }
    let mut out = String::new();
    for line in text.split_inclusive('\n') {
        let value = line
            .strip_suffix("\r\n")
            .or_else(|| line.strip_suffix('\n'))
            .unwrap_or(line);
        out.push_str(&words(value)?);
        out.push_str(&line[value.len()..]);
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn amounts() {
        for (n, result) in [
            ("42", "Сорок два"),
            ("0,00", "Ноль рублей 00 копеек"),
            ("1,01", "Один рубль 01 копейка"),
            ("2-02", "Два рубля 02 копейки"),
            ("5,11", "Пять рублей 11 копеек"),
            ("11,21", "Одиннадцать рублей 21 копейка"),
            ("21-05", "Двадцать один рубль 05 копеек"),
            ("22,22", "Двадцать два рубля 22 копейки"),
            ("25,25", "Двадцать пять рублей 25 копеек"),
            ("102001", "Сто две тысячи один"),
            ("11001002", "Одиннадцать миллионов одна тысяча два"),
        ] {
            assert_eq!(words(n).unwrap(), result)
        }
        assert!(words("999999999999999").is_ok());
        for v in [
            "",
            "000",
            " ",
            "+1",
            "-2",
            "1.05",
            "1,5",
            "1--02",
            "1000000000000000",
            "1,03₽",
        ] {
            assert!(words(v).is_err())
        }
    }
    #[test]
    fn explicit_changes() {
        let mut cfg = Config::default();
        for (a, b) in [
            ("рук", "ruk"),
            ("привет", "privet"),
            ("Щука! 🙂", "Shchuka! 🙂"),
        ] {
            assert_eq!(translit(&cfg, a, "RU"), b);
            assert_eq!(translit(&cfg, b, "EN"), a)
        }
        cfg.lists
            .entry("translit".into())
            .or_default()
            .insert("щ".into(), "sch".into());
        assert_eq!(translit(&cfg, "щука", "RU"), "schuka");
        assert_eq!(translit(&cfg, "schuka", "EN"), "щука");
        assert_eq!(change_case("invert", "Привет-2").unwrap(), "пРИВЕТ-2");
    }
}
