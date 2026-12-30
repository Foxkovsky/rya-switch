//! Shared physical key maps for Linux, Windows and macOS. No host dependencies.

// Physical keys from the number row through the bottom row, unshifted then shifted.
pub(super) const US: &str = concat!(
    "`1234567890-=qwertyuiop[]\\asdfghjkl;'zxcvbnm,./",
    "~!@#$%^&*()_+QWERTYUIOP{}|ASDFGHJKL:\"ZXCVBNM<>?"
);
pub(super) const GB: &str = concat!(
    "`1234567890-=qwertyuiop[]#asdfghjkl;'zxcvbnm,./",
    "¬!\"£$%^&*()_+QWERTYUIOP{}~ASDFGHJKL:@ZXCVBNM<>?"
);
pub(super) const RU: &str = concat!(
    "ё1234567890-=йцукенгшщзхъ\\фывапролджэячсмитьбю.",
    "Ё!\"№;%:?*()_+ЙЦУКЕНГШЩЗХЪ/ФЫВАПРОЛДЖЭЯЧСМИТЬБЮ,"
);
pub(super) const RU_MAC: &str = concat!(
    "<1234567890-=йцукенгшщзхъёфывапролджэячсмитьбю/",
    ">!\"№%:,.;()_+ЙЦУКЕНГШЩЗХЪЁФЫВАПРОЛДЖЭЯЧСМИТЬБЮ?"
);

// Build each layout/direction once. Do not scan both keyboard rows again
// for every letter of every word. Unknown Unicode scalars pass through.
pub(crate) fn mapper(reverse: bool, mac: bool, gb: bool) -> impl Fn(char) -> char {
    use std::sync::OnceLock;
    fn slot(ch: char) -> Option<usize> {
        match ch {
            '\0'..='\u{7f}' => Some(ch as usize),
            'Ё'..='ё' => Some(128 + ch as usize - 'Ё' as usize),
            '£' => Some(209),
            '¬' => Some(210),
            '№' => Some(211),
            _ => None,
        }
    }
    static MAPS: [OnceLock<[char; 212]>; 8] = [const { OnceLock::new() }; 8];
    let index = 4 * usize::from(mac) + 2 * usize::from(gb) + usize::from(reverse);
    let map = MAPS[index].get_or_init(|| {
        let ru = if mac { RU_MAC } else { RU };
        let en = if gb { GB } else { US };
        let (src, dst) = if reverse { (ru, en) } else { (en, ru) };
        let mut table = ['\0'; 212];
        for (key, value) in src.chars().zip(dst.chars()) {
            table[slot(key).expect("physical keyboard key")] = value;
        }
        table
    });
    move |ch| {
        slot(ch)
            .map(|i| map[i])
            .filter(|v| *v != '\0')
            .unwrap_or(ch)
    }
}
