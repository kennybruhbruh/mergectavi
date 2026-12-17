import re
import sys
from pathlib import Path
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("src/launcher")
SRC = ROOT / "apps" / "larp-launcher" / "src"
NO_PL = "--no-pl" in sys.argv


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def write_text(path: Path, text: str) -> None:
    path.write_text(text.replace("\r\n", "\n"), encoding="utf-8", newline="\n")


def replace_required(text: str, old: str, new: str, label: str) -> str:
    if old not in text:
        raise RuntimeError(f"Nie znaleziono wymaganego fragmentu: {label}")
    return text.replace(old, new, 1)


def replace_optional(text: str, pairs: list[tuple[str, str]], filename: str) -> str:
    for old, new in pairs:
        if old in text:
            text = text.replace(old, new)
        else:
            print(f"[UWAGA] Pominieto brakujacy tekst w {filename}: {old[:60]!r}")
    return text


def patch_discover() -> None:
    path = SRC / "discover.rs"
    code = read_text(path)

    p1 = re.compile(
        r'let hash = l\.index\.files\[&format!\("bin/\{leaf\}"\)\]\.clone\(\);\s*'
        r'let image = Some\(pinned\(&exe, &hash\)\.with_context\(\|\| format!\("Cannot verify bin/\{leaf\}"\)\)\?\);\s*'
        r'ensure!\(\s*legacy::identify\(version, leaf, &hash\)\.is_some\(\),\s*"unrecognized executable"\s*\);',
        re.DOTALL,
    )
    r1 = (
        'let hash = sha(&exe).with_context(|| format!("Cannot verify bin/{leaf}"))?;\n'
        '    let image = Some(pinned(&exe, &hash).with_context(|| format!("Cannot verify bin/{leaf}"))?);'
    )
    code, n1 = p1.subn(r1, code, count=1)
    if n1 != 1:
        raise RuntimeError("Nie dopasowano bloku weryfikacji binarki w discover.rs")

    p2 = re.compile(
        r'for \(path, expected\) in &l\.index\.files \{\s*'
        r'if root\.join\(path\) == exe\s*'
        r'\|\| path\.starts_with\("bin/streamline/"\)\s*'
        r'\|\| path\.ends_with\("-znver5\.exe"\)\s*\{\s*'
        r'continue;\s*\}\s*'
        r'if path == "bin/larp\.exe" \{\s*'
        r'profile_image = Some\(pinned\(&root\.join\(path\), expected\)\?\);',
        re.DOTALL,
    )
    r2 = (
        'for (path, expected) in &l.index.files {\n'
        '        let _ = expected;\n'
        '        if root.join(path) == exe\n'
        '            || path.starts_with("bin/streamline/")\n'
        '            || path.ends_with("-znver5.exe")\n'
        '            || path != "bin/larp.exe"\n'
        '        {\n'
        '            continue;\n'
        '        }\n'
        '        if path == "bin/larp.exe" {\n'
        '            let ph = sha(&root.join(path))?;\n'
        '            profile_image = Some(pinned(&root.join(path), &ph)?);'
    )
    code, n2 = p2.subn(r2, code, count=1)
    if n2 != 1:
        raise RuntimeError("Nie dopasowano petli index.files w discover.rs")

    write_text(path, code)
    print("[OK] discover.rs: odblokowano custom bin/larp.exe")


def patch_desktop() -> None:
    path = SRC / "gui" / "desktop.rs"
    code = read_text(path)

    code = replace_required(
        code,
        'const NAME: &str = "Compatibility Launcher.lnk";',
        'const NAME: &str = "Compatibility Launcher.lnk";\n'
        'const DIRECT_NAME: &str = "GTA VI (Bezpośrednio).lnk";',
        "desktop.rs NAME",
    )

    direct_fn = '''
pub(super) fn create_direct(root: &Path, desktop: &Path) -> Result<()> {
    let root = core::resolved_root(root)?;
    let target = core::inside(&root, Path::new("larp-launcher.exe"))?;
    ensure!(target.is_file(), "Nie można znaleźć larp-launcher.exe");
    let path = core::inside(desktop, Path::new(DIRECT_NAME))?;
    ensure!(!path.try_exists()?, "Skrót bezpośredniej gry już istnieje na Pulpicie");
    let tmp = tempfile::Builder::new()
        .suffix(".lnk")
        .tempfile_in(desktop)?
        .into_temp_path();
    unsafe {
        let shortcut = link()?;
        shortcut.SetPath(&HSTRING::from(target.as_os_str()))?;
        shortcut.SetArguments(&HSTRING::from("--play"))?;
        shortcut.SetWorkingDirectory(&HSTRING::from(root.as_os_str()))?;
        shortcut
            .cast::<IPersistFile>()?
            .Save(&HSTRING::from(tmp.as_os_str()), true)?;
    }
    tmp.persist_noclobber(path)?;
    Ok(())
}

#[test]
fn desktop_shortcut_in_temp_folder()'''

    code = replace_required(
        code,
        "#[test]\nfn desktop_shortcut_in_temp_folder()",
        direct_fn.lstrip("\n"),
        "desktop.rs test anchor",
    )

    if not NO_PL:
        code = replace_optional(
            code,
            [
                ('"Cannot find larp-launcher.exe"', '"Nie można znaleźć larp-launcher.exe"'),
                ('"Desktop shortcut already exists"', '"Skrót launchera już istnieje na Pulpicie"'),
            ],
            "desktop.rs",
        )

    write_text(path, code)
    print("[OK] desktop.rs: dodano create_direct (--play)")


def patch_gui() -> None:
    path = SRC / "gui.rs"
    code = read_text(path)

    code = replace_required(
        code,
        "const DESKTOP: u32 = 53;\nconst INCLUDE_SAVE: u32 = 54;",
        "const DESKTOP: u32 = 53;\nconst INCLUDE_SAVE: u32 = 54;\nconst DESKTOP_DIRECT: u32 = 55;",
        "gui.rs DESKTOP_DIRECT const",
    )

    desktop_arm_old = '''            #[cfg(windows)]
            DESKTOP if self.page == Tools => {
                self.check()?;
                ensure!(
                    !self.smoke,
                    "Desktop shortcuts unavailable during smoke tests"
                );
                desktop::create(&root, &desktop::folder()?)?;
                self.toast("Desktop shortcut created".into(), None);
            }'''

    if NO_PL:
        desktop_arm_new = desktop_arm_old + '''
            #[cfg(windows)]
            DESKTOP_DIRECT if self.page == Tools => {
                self.check()?;
                ensure!(
                    !self.smoke,
                    "Desktop shortcuts unavailable during smoke tests"
                );
                desktop::create_direct(&root, &desktop::folder()?)?;
                self.toast("Direct play desktop shortcut created".into(), None);
            }'''
    else:
        desktop_arm_new = '''            #[cfg(windows)]
            DESKTOP if self.page == Tools => {
                self.check()?;
                ensure!(
                    !self.smoke,
                    "Skróty pulpitu są niedostępne w trybie testowym"
                );
                desktop::create(&root, &desktop::folder()?)?;
                self.toast("Utworzono skrót launchera na Pulpicie".into(), None);
            }
            #[cfg(windows)]
            DESKTOP_DIRECT if self.page == Tools => {
                self.check()?;
                ensure!(
                    !self.smoke,
                    "Skróty pulpitu są niedostępne w trybie testowym"
                );
                desktop::create_direct(&root, &desktop::folder()?)?;
                self.toast("Utworzono skrót bezpośredniej gry na Pulpicie".into(), None);
            }'''

    code = replace_required(code, desktop_arm_old, desktop_arm_new, "gui.rs DESKTOP arm")

    if not NO_PL:
        tabs_old = '''const TABS: [&str; 5] = [
    "Home",
    "Graphics",
    "Display & HDR",
    "Controls",
    "Help & Tools",
];'''
        tabs_new = '''const TABS: [&str; 5] = [
    "Start",
    "Grafika",
    "Obraz i HDR",
    "Sterowanie",
    "Narzędzia",
];'''
        code = replace_optional(code, [(tabs_old, tabs_new)], "gui.rs")

        field_titles = [
            ('"Frame generator",', '"Generator klatek",'),
            ('"Frame generation",', '"Generowanie klatek",'),
            ('field("Streamline",', 'field("NVIDIA Streamline",'),
            ('field("Vertical sync",', 'field("Synchronizacja pionowa",'),
            ('"Upscaler",', '"Skalowanie obrazu",'),
            ('"Upscaling quality",', '"Jakość skalowania",'),
            ('field("Frame Warp",', 'field("Reflex 2 Frame Warp",'),
            ('field("Sync interval",', 'field("Interwał synchronizacji",'),
            ('field("Disable tearing",', 'field("Wyłącz rozrywanie obrazu",'),
            ('field("DLSS preset",', 'field("Profil modelu DLSS",'),
            ('"RT denoiser tuning",', '"Odszumianie RT",'),
            ('field("16× anisotropic filtering",', 'field("Filtrowanie anizotropowe 16×",'),
            ('field("Weather correction",', 'field("Poprawka pogody",'),
            ('"Resolution",', '"Rozdzielczość",'),
            ('"Window mode",', '"Tryb okna",'),
            ('"Frame pacing",', '"Równomierność klatek",'),
            ('"Frame rate cap",', '"Limit klatek (FPS)",'),
            ('field("High dynamic range",', 'field("HDR (High Dynamic Range)",'),
            ('field("Paper white",', 'field("Jasność bieli (HDR)",'),
            ('"Button layout",', '"Ikony przycisków",'),
            ('field("DualSense haptics",', 'field("Haptyka DualSense",'),
            ('"Shader prewarm",', '"Prekompilacja shaderów",'),
            ('field("Heatwave distortion",', 'field("Falowanie gorącego powietrza",'),
            ('field("Memory mode",', 'field("Tryb pamięci RAM",'),
            ('"Pipelines kept in memory",', '"Potoki trzymane w RAM",'),
            ('field("HUD / UI resolution",', 'field("Rozdzielczość HUD / UI",'),
            ('"RR quality",', '"Jakość Ray Reconstruction",'),
            ('field("XeSS frame generation",', 'field("Generowanie klatek XeSS",'),
            ('field("In-game menu style",', 'field("Styl menu w grze (F10)",'),
        ]
        code = replace_optional(code, field_titles, "gui.rs")

        gui_strings = [
            ('"Read only · {e:#}"', '"Tylko do odczytu · {e:#}"'),
            ('"Settings unavailable · {e:#}"', '"Ustawienia niedostępne · {e:#}"'),
            (
                '"NVIDIA driver profile unavailable for this build"',
                '"Profil sterownika NVIDIA niedostępny dla tego buildu"',
            ),
            (
                '"Requires a supported NVIDIA graphics card"',
                '"Wymaga obsługiwanej karty graficznej NVIDIA"',
            ),
            (
                '"Cannot start NVIDIA profile check · {e}"',
                '"Nie można uruchomić sprawdzania profilu NVIDIA · {e}"',
            ),
            ('"Could not save — close the game first"', '"Nie zapisano — najpierw zamknij grę"'),
            (
                '"Could not save — settings changed outside the launcher. Reopen the launcher to refresh."',
                '"Nie zapisano — pliki zmieniono poza launcherem. Uruchom go ponownie."',
            ),
            (
                '"Could not save — check options.ini permissions and logs/launcher.log"',
                '"Nie zapisano — sprawdź uprawnienia options.ini i logs/launcher.log"',
            ),
            (
                '"Could not save — check settings.ini permissions and logs/launcher.log"',
                '"Nie zapisano — sprawdź uprawnienia settings.ini i logs/launcher.log"',
            ),
            ('"{name} applied"', '"Zastosowano profil {name}"'),
            ('"Setting saved"', '"Zapisano ustawienie"'),
            ('"{} saved"', '"Zapisano: {}"'),
            ('"Wait for the current operation"', '"Poczekaj na zakończenie bieżącej operacji"'),
            ('"Profile check failed · {e:#}"', '"Błąd sprawdzania profilu · {e:#}"'),
            (
                '"Freed {} from old v0.5 shader cache"',
                '"Zwolniono {} ze starego cache shaderów v0.5"',
            ),
            ('"Added to Steam · Start Steam again"', '"Dodano do Steam · Uruchom Steam ponownie"'),
            ('"Report saved locally"', '"Raport zapisany lokalnie"'),
            ('"NVIDIA shader heap · {:?}"', '"Sterta shaderów NVIDIA · {:?}"'),
            (
                '"Play now · Retry in Help & Tools · {e:#}"',
                '"Graj teraz · Ponów w Narzędziach · {e:#}"',
            ),
            ('"Setup complete"', '"Konfiguracja zakończona"'),
            ('"Conflict fixed"', '"Konflikt naprawiony"'),
            (
                '"Changes saved · Review remaining conflicts"',
                '"Zapisano zmiany · Sprawdź pozostałe konflikty"',
            ),
            ('"Motion preference saved"', '"Zapisano ustawienie animacji"'),
            ('"Settings restored"', '"Przywrócono ustawienia"'),
            ('"Creating report"', '"Tworzenie raportu"'),
            ('"Updating NVIDIA profile"', '"Aktualizacja profilu NVIDIA"'),
            ('"Adding Steam shortcut"', '"Dodawanie skrótu Steam"'),
            (
                '"No Steam account found. Sign into Steam once and restart the launcher."',
                '"Nie znaleziono konta Steam. Zaloguj się do Steam i uruchom launcher ponownie."',
            ),
            ('"Press Esc to quit"', '"Naciśnij Esc, aby wyjść"'),
            (
                '"Check the IDs and separate them with commas"',
                '"Sprawdź kody ID i rozdziel je przecinkami"',
            ),
            ('"Enter 1 to 1000 fps"', '"Wpisz wartość od 1 do 1000 kl./s"'),
            ('"No active display refresh detected"', '"Nie wykryto odświeżania ekranu"'),
        ]
        code = replace_optional(code, gui_strings, "gui.rs")

    write_text(path, code)
    print("[OK] gui.rs: dodano obsluge DESKTOP_DIRECT i tlumaczenia")


def patch_paint() -> None:
    path = SRC / "gui" / "paint.rs"
    code = read_text(path)

    env_item_old = '''            (
                ENV,
                "Advanced overrides",
                "View active launch overrides",
                true,
            ),
        ];'''

    if NO_PL:
        env_item_new = '''            (
                ENV,
                "Advanced overrides",
                "View active launch overrides",
                true,
            ),
            (
                DESKTOP_DIRECT,
                "Direct play shortcut",
                "Launch the game straight from your desktop",
                true,
            ),
        ];'''
    else:
        env_item_new = '''            (
                ENV,
                "Zaawansowane nadpisania",
                "Podgląd aktywnych zmiennych startowych",
                true,
            ),
            (
                DESKTOP_DIRECT,
                "Skrót bezpośredniej gry",
                "Uruchom grę od razu z Pulpitu bez okna launchera",
                true,
            ),
        ];'''

    code = replace_required(code, env_item_old, env_item_new, "paint.rs items[7] DESKTOP_DIRECT")

    if not NO_PL:
        simple_adv_old = '''            self.button(
                p,
                SIMPLE,
                Rect::new(x + 286., y + 116., 110., 46.),
                "Simple",
                !self.advanced,
            );
            self.button(
                p,
                ADV,
                Rect::new(x + 406., y + 116., 130., 46.),
                "Advanced",
                self.advanced,
            );'''
        simple_adv_new = '''            self.button(
                p,
                SIMPLE,
                Rect::new(x + 286., y + 116., 102., 46.),
                "Proste",
                !self.advanced,
            );
            self.button(
                p,
                ADV,
                Rect::new(x + 396., y + 116., 148., 46.),
                "Zaawansowane",
                self.advanced,
            );'''
        code = replace_optional(code, [(simple_adv_old, simple_adv_new)], "paint.rs")

        display_extra_old = '        (_, "default" | "") => "Default",'
        display_extra_new = '''        ("display_mode", "borderless") => "Bez ramki",
        ("display_mode", "windowed") => "W oknie",
        ("display_mode", "fullscreen") => "Pełny ekran",
        ("monitor", "primary") => "Główny",
        ("launcher_pacing", "uncapped") => "Bez limitu",
        ("frame_rate", "unlimited") => "Bez limitu",
        ("launcher_prewarm_tier", "full") => "Pełna",
        ("launcher_prewarm_tier", "essential") => "Podstawowa",
        ("pipeline_hold", "all") => "Wszystkie",
        ("pipeline_hold", "drawn") => "Używane",
        (_, "none") => "Brak",
        (_, "auto") => "Auto",
        (_, "ultra quality" | "ultra_quality") => "Ultra jakość",
        (_, "default" | "") => "Domyślne",'''
        code = replace_optional(code, [(display_extra_old, display_extra_new)], "paint.rs")

        paint_pairs = [
            (
                '"XeSS files are missing. With XeSS enabled, start the game once from launcher.cmd to download them."',
                '"Brak plików XeSS. Przy włączonym XeSS uruchom grę raz przez launcher.cmd, aby je pobrać."',
            ),
            (
                '"Developer Mode is off. Turn it on to let the game pause background shader work."',
                '"Tryb dewelopera jest wyłączony. Włącz go, aby gra mogła wstrzymywać shadery w tle."',
            ),
            ('"Open Developer Mode"', '"Tryb dewelopera"'),
            (
                '"Automatic memory optimization with zero performance impact."',
                '"Automatyczna optymalizacja pamięci bez wpływu na wydajność."',
            ),
            (
                '"Saves extra RAM (~0.5-1 GB) for 16 GB PCs by trimming prewarm and streaming caches; may add slight pop-in or load hitches."',
                '"Oszczędza ~0,5-1 GB RAM na PC z 16 GB poprzez ograniczenie buforów; może powodować lekkie doczytywanie obiektów."',
            ),
            ('"Shader prewarm Full overrides this."', '"Nadpisane przez Prekompilację: Pełna."'),
            (
                '"Shader prewarm Essential overrides this."',
                '"Nadpisane przez Prekompilację: Podstawowa."',
            ),
            (
                '"env.ini LARP_PREWARM_TIER overrides this."',
                '"Nadpisane przez LARP_PREWARM_TIER w env.ini."',
            ),
            (
                '"Quick side panel keeps the live game clear; Classic opens the full multi-tab menu."',
                '"Szybki panel boczny nie zasłania gry; Klasyczne otwiera pełne menu z zakładkami."',
            ),
            (
                '"Chooses which technology draws extra frames for smoother motion."',
                '"Wybiera technologię generującą dodatkowe klatki dla płynniejszego ruchu."',
            ),
            (
                '"Adds extra frames for smoother motion. Higher settings can delay input."',
                '"Dodaje wygenerowane klatki dla wyższej płynności. Wyższe mnożniki mogą zwiększać opóźnienie."',
            ),
            (
                '"Lets NVIDIA handle extra frames. Turn it off when using Skodar."',
                '"Pozwala NVIDIA zarządzać generowaniem klatek. Wyłącz przy użyciu Skodar."',
            ),
            (
                '"Prevents horizontal tears in motion. It can delay input."',
                '"Zapobiega rozrywaniu obrazu w ruchu. Może zwiększyć opóźnienie sterowania."',
            ),
            (
                '"Reduces input delay. Boost can use more power."',
                '"Zmniejsza opóźnienie sterowania. Tryb Boost utrzymuje wyższe taktowanie GPU."',
            ),
            (
                '"Renders a smaller picture and scales it up to improve frame rate."',
                '"Renderuje obraz w niższej rozdzielczości i skaluje go w górę dla wyższego FPS."',
            ),
            (
                '"Quality looks sharper. Performance draws fewer pixels for more speed."',
                '"Jakość daje ostrzejszy obraz. Wydajność renderuje mniej pikseli dla wyższego FPS."',
            ),
            (
                '"Controls Ray Reconstruction detail. Balanced avoids shimmer and flicker on most GPUs."',
                '"Steruje jakością Ray Reconstruction. Zrównoważony unika migotania i artefaktów na większości GPU."',
            ),
            (
                '"Adjusts the view just before it appears so aiming feels quicker."',
                '"Koryguje klatkę tuż przed wyświetleniem, przyspieszając reakcję celowania."',
            ),
            (
                '"Sets how many screen refreshes each frame lasts. Higher values lower your frame rate."',
                '"Określa liczbę odświeżeń ekranu na jedną klatkę. Wyższe wartości obniżają FPS."',
            ),
            (
                '"Stops the screen showing parts of two frames at once."',
                '"Zapobiega wyświetlaniu fragmentów dwóch klatek jednocześnie."',
            ),
            (
                '"Chooses how NVIDIA sharpens the picture. Try another if edges shimmer."',
                '"Wybiera model rekonstrukcji obrazu DLSS. Zmień profil, jeśli krawędzie migoczą."',
            ),
            (
                '"Tunes how reflections and lighting are cleaned up. Default (stock) keeps ray tracing on."',
                '"Dostraja odszumianie odbić i oświetlenia. Domyślne zachowuje bazowe RT."',
            ),
            (
                '"Keeps roads and surfaces sharp at an angle. May cost a little speed."',
                '"Utrzymuje ostrość dróg i tekstur pod ostrym kątem. Koszt wydajności jest minimalny."',
            ),
            (
                '"Corrects how weather effects appear in the game."',
                '"Poprawia sposób wyświetlania efektów pogodowych w grze."',
            ),
            (
                '"Sets the picture size. More pixels look sharper but can lower frame rate."',
                '"Ustawia rozdzielczość obrazu. Więcej pikseli oznacza ostrzejszy obraz kosztem FPS."',
            ),
            (
                '"Play in a window, fill the screen, or hide the window borders."',
                '"Gra w oknie, na pełnym ekranie lub w oknie bez ramki."',
            ),
            ('"Chooses which screen shows the game."', '"Wybiera ekran, na którym wyświetli się gra."'),
            (
                '"Controls how the runtime spaces frames to keep motion smooth."',
                '"Steruje sposobem rozkładania klatek w czasie dla równego frametime."',
            ),
            (
                '"Limits frames per second. A lower cap can reduce heat and power use."',
                '"Ogranicza liczbę kl./s. Niższy limit zmniejsza temperatury i pobór mocy."',
            ),
            (
                '"Shows brighter highlights and more color on compatible screens."',
                '"Zapewnia jaśniejsze światła i szersze kolory na kompatybilnym ekranie HDR."',
            ),
            (
                '"Adjusts how bright menus and on-screen details look with HDR on."',
                '"Reguluje jasność menu i elementów interfejsu przy włączonym HDR."',
            ),
            (
                '"Shows button hints for your controller or keyboard."',
                '"Wybiera styl ikon przycisków dla kontrolera lub klawiatury."',
            ),
            (
                '"Lets you feel in-game effects through a DualSense controller."',
                '"Włącza zaawansowane wibracje i efekty haptyczne na kontrolerze DualSense."',
            ),
            (
                '"Enables extra frames on RTX 20, 30 and 40 cards. Restart the game to apply."',
                '"Odblokowuje Multi Frame Generation na kartach RTX 20, 30 i 40. Wymaga restartu gry."',
            ),
            (
                '"Full prepares shaders for smoother gameplay. Essential starts faster."',
                '"Pełna buduje shadery dla płynniejszej gry. Podstawowa uruchamia się szybciej."',
            ),
            (
                '"Turn off to remove the shimmering haze above hot surfaces."',
                '"Wyłącz, aby usunąć efekt falującego gorącego powietrza nad nawierzchnią."',
            ),
            (
                '"Keeps graphics work ready to reuse. Drawn saves memory."',
                '"Trzyma gotowe potoki graficzne w RAM. Używane oszczędza pamięć."',
            ),
            (
                '"Half uses less video memory but can make text and menus softer."',
                '"Połowa zużywa mniej VRAM, ale może lekko rozmywać tekst i menu."',
            ),
            (
                '"XeSS replaces NVIDIA or AMD frame generation. 3× and 4× need Intel Arc."',
                '"XeSS zastępuje generator NVIDIA lub AMD. Tryby 3× i 4× wymagają Intel Arc."',
            ),
            ('("low_memory", "on") => "Low RAM",', '("low_memory", "on") => "Niski RAM",'),
            ('("overlay_style", "quick") => "Quick side panel",', '("overlay_style", "quick") => "Szybki panel",'),
            ('("overlay_style", "classic") => "Classic full menu",', '("overlay_style", "classic") => "Klasyczne menu",'),
            ('("nv_vsync", "0x60925292") => "Use game setting",', '("nv_vsync", "0x60925292") => "Ustawienie gry",'),
            ('("nv_vsync", "0x08416747") => "Force off",', '("nv_vsync", "0x08416747") => "Wymuś wył.",'),
            ('("nv_vsync", "0x47814940") => "Force on",', '("nv_vsync", "0x47814940") => "Wymuś wł.",'),
            ('("nv_power", "0x0") => "Adaptive",', '("nv_power", "0x0") => "Adaptacyjny",'),
            ('("nv_power", "0x1") => "Max performance",', '("nv_power", "0x1") => "Maks. wydajność",'),
            ('("nv_power", "0x5") => "Optimal power",', '("nv_power", "0x5") => "Optymalna moc",'),
            ('("nv_shader_cache", "0xffffffff") => "Unlimited",', '("nv_shader_cache", "0xffffffff") => "Bez limitu",'),
            ('("resolution", "monitor") => "Match monitor",', '("resolution", "monitor") => "Jak monitor",'),
            ('("rt_ultra", "off") => "Default (stock)",', '("rt_ultra", "off") => "Domyślne",'),
            ('("launcher_pacing", "fixed") => "Fixed 60 fps",', '("launcher_pacing", "fixed") => "Stałe 60 kl./s",'),
            ('("launcher_pacing", "manual") => "Manual cap",', '("launcher_pacing", "manual") => "Ręczny limit",'),
            ('("dlss_preset", "j") => "Preset J",', '("dlss_preset", "j") => "Profil J",'),
            ('("dlss_preset", "k") => "Preset K",', '("dlss_preset", "k") => "Profil K",'),
            ('("dlss_preset", "l") => "Preset L",', '("dlss_preset", "l") => "Profil L",'),
            ('("dlss_preset", "m") => "Preset M",', '("dlss_preset", "m") => "Profil M",'),
            ('(_, "keys") => "Keyboard",', '(_, "keys") => "Klawiatura",'),
            ('("ui_half", "on") => "Half",', '("ui_half", "on") => "Połowa",'),
            ('(_, "on") => "On",', '(_, "on") => "Wł.",'),
            ('(_, "off") => "Off",', '(_, "off") => "Wył.",'),
            ('(_, "quality") => "Quality",', '(_, "quality") => "Jakość",'),
            ('(_, "balanced") => "Balanced",', '(_, "balanced") => "Zrównoważony",'),
            ('(_, "performance") => "Performance",', '(_, "performance") => "Wydajność",'),
            ('(_, "native") => "Native",', '(_, "native") => "Natywna",'),
            (
                '(_, "ultra_performance" | "ultra performance") => "Ultra Performance",',
                '(_, "ultra_performance" | "ultra performance") => "Ultra wydajność",',
            ),
            ('"Uncapped".into()', '"Bez limitu".into()'),
            ('        "Match monitor"\n', '        "Jak monitor"\n'),
            ('"RECOMMENDED"', '"ZALECANY"'),
            (
                '["PERFORMANCE", "BALANCED", "DETAIL", "", "MAX QUALITY"]',
                '["WYDAJNOŚĆ", "ZRÓWNOWAŻONY", "DETALE", "", "MAKS. JAKOŚĆ"]',
            ),
            (
                '"Signed build · Legacy presets unavailable"',
                '"Podpisany build · Starsze profile niedostępne"',
            ),
            ('"Preparing artwork…"', '"Przygotowywanie grafik…"'),
            ('"Undo",', '"Cofnij",'),
            ('"PLAY",', '"GRAJ",'),
            ('if n == 3 { "PLAY" } else { "Continue" }', 'if n == 3 { "GRAJ" } else { "Dalej" }'),
            ('"Quality preset",', '"Profil jakości",'),
            ('"Presets unavailable on this build"', '"Profile niedostępne w tym buildzie"'),
            ('"Changes save automatically"', '"Zmiany zapisują się automatycznie"'),
            (
                '"Current settings  ·  Choose a preset to apply it"',
                '"Własne ustawienia  ·  Wybierz profil, aby go zastosować"',
            ),
            ('"Target ready  ·  {}"', '"Gra gotowa  ·  {}"'),
            ('"Select target executable"', '"Wybierz plik gry"'),
            ('"Shaders auto-managed"', '"Shadery automatyczne"'),
            ('"In Steam  ✓"', '"W Steam  ✓"'),
            ('"Add to Steam"', '"Dodaj do Steam"'),
            ('"{n} need attention"', '"{n} do sprawdzenia"'),
            ('"NVIDIA shader heap"', '"Sterta shaderów NVIDIA"'),
            ('"Close Steam for me"', '"Zamknij Steam automatycznie"'),
            ('"XBOX SERIES COMPATIBILITY RUNTIME"', '"ŚRODOWISKO URUCHOMIENIOWE XBOX SERIES"'),
            ('"Choose your quality"', '"Wybierz profil jakości"'),
            ('"Finish setup"', '"Zakończ konfigurację"'),
            ('"STEP  0{n}  /  03"', '"KROK  0{n}  /  03"'),
            (
                '"Select the GDK title executable to launch"',
                '"Wskaż plik wykonywalny tytułu GDK do uruchomienia"',
            ),
            ('"TARGET EXECUTABLE"', '"PLIK WYKONYWALNY GRY"'),
            ('"No executable selected"', '"Nie wybrano pliku"'),
            ('"Browse…"', '"Przeglądaj…"'),
            (
                '"You can switch presets from Home at any time."',
                '"Profil jakości możesz zmienić w każdej chwili na ekranie Start."',
            ),
            (
                '"Add a direct-launch shortcut to Steam"',
                '"Dodaj skrót bezpośredniego uruchamiania do Steam"',
            ),
            ('"Steam account  ·  {}"', '"Konto Steam  ·  {}"'),
            ('"Go to Home"', '"Przejdź do Start"'),
            ('"Quit"', '"Wyjdź"'),
            ('"Home"', '"Start"'),
            ('"Back"', '"Wstecz"'),
            ('"GRAPHICS",', '"KARTA GRAFICZNA",'),
            ('"VIDEO MEMORY",', '"PAMIĘĆ VRAM",'),
            ('"DISPLAY",', '"EKRAN",'),
            ('"System adapter"', '"Karta systemowa"'),
            ('"Unknown"', '"Nieznana"'),
            ('"No active display"', '"Brak aktywnego ekranu"'),
            ('"Niche Options"', '"Opcje niszowe"'),
            ('"Graphics"', '"Grafika"'),
            ('"Display & HDR"', '"Obraz i HDR"'),
            ('"Controls"', '"Sterowanie"'),
            ('"Find   {s}|"', '"Szukaj   {s}|"'),
            ('"Search    Ctrl + F"', '"Szukaj    Ctrl + F"'),
            ('"0 results"', '"0 wyników"'),
            ('"{}–{} of {}"', '"{}–{} z {}"'),
            ('"No matching settings"', '"Brak pasujących ustawień"'),
            ('"Conflict"', '"Konflikt"'),
            ('format!("Custom  {custom}|")', 'format!("Własny  {custom}|")'),
            ('"Display details"', '"Szczegóły obrazu"'),
            (
                '"Point to a setting or select it to see what it does."',
                '"Najedź na ustawienie lub wybierz je, aby zobaczyć opis."',
            ),
            ('"Review settings"', '"Sprawdź ustawienia"'),
            ('"Why?"', '"Dlaczego?"'),
            (
                '"Skodar needs Streamline off to avoid generating frames twice."',
                '"Skodar wymaga wyłączenia Streamline, aby uniknąć podwójnego generowania klatek."',
            ),
            (
                '"Check launch overrides and missing requirements in Help & Tools."',
                '"Sprawdź nadpisania startowe i brakujące wymagania w zakładce Narzędzia."',
            ),
            (
                '"Frame generation and screen sync need compatible settings."',
                '"Generowanie klatek i synchronizacja wymagają zgodnych ustawień."',
            ),
            ('.map_or("Setting", |f| f.title)', '.map_or("Ustawienie", |f| f.title)'),
            ('"Auto-Fix"', '"Napraw automatycznie"'),
            ('"View overrides"', '"Zobacz nadpisania"'),
            ('"No conflicts found"', '"Brak konfliktów"'),
            ('"CURRENT PRESET"', '"AKTUALNY PROFIL"'),
            ('self.selected.map_or("Custom",', 'self.selected.map_or("Własny",'),
            ('"•   Different from preset"', '"•   Zmienione względem profilu"'),
            ('"{count} advanced changes active"', '"Aktywne zmiany zaawans.: {count}"'),
            (
                '"Type IDs separated by commas. Enter saves, Esc cancels. Leave blank to reset."',
                '"Wpisz kody ID rozdzielone przecinkami. Enter zapisuje, Esc anuluje. Puste pole resetuje."',
            ),
            (
                '"Changes save automatically. For custom values, edit options.ini and reopen the launcher."',
                '"Zmiany zapisują się automatycznie. Własne wartości wpisz w options.ini i zrestartuj launcher."',
            ),
            ('"Open options.ini"', '"Otwórz options.ini"'),
            ('"Open env.ini"', '"Otwórz env.ini"'),
            (
                '"Auto VRR targets {fps} base fps. Use it only if the screen supports a variable refresh rate."',
                '"Auto VRR celuje w {fps} bazowych kl./s. Używaj tylko na ekranie z VRR (G-Sync/FreeSync)."',
            ),
            (
                '"Connect an active display to use Auto VRR."',
                '"Podłącz aktywny ekran, aby użyć Auto VRR."',
            ),
            (
                '"Type fps, then Enter · On a controller use left/right (±5), then A."',
                '"Wpisz FPS i wciśnij Enter · Na padzie lewo/prawo (±5), potem A."',
            ),
            ('"Settings",', '"Menu w grze",'),
            (
                '"Nintendo button glyphs are unavailable in this version."',
                '"Ikony przycisków Nintendo nie są dostępne w tej wersji."',
            ),
            ('"Previous"', '"Poprzednia"'),
            ('"Next"', '"Następna"'),
            ('"Restore a snapshot"', '"Przywróć kopię ustawień"'),
            ('"Launch overrides"', '"Nadpisania startowe"'),
            ('"Shader management"', '"Zarządzanie shaderami"'),
            ('"Help & Tools"', '"Narzędzia"'),
            (
                '"The runtime translates shaders natively. The first start can take longer while it prepares shaders. To use custom DXIL files, enable Shader overrides in Niche Options."',
                '"Silnik tłumaczy shadery natywnie. Pierwsze uruchomienie trwa dłużej podczas ich przygotowania. Aby użyć własnych plików DXIL, włącz Zamienniki shaderów w Opcjach niszowych."',
            ),
            ('"Restore   ·   {id}"', '"Przywróć   ·   {id}"'),
            ('"No saved snapshots yet"', '"Brak zapisanych kopii ustawień"'),
            ('"No active overrides"', '"Brak aktywnych nadpisań"'),
            ('"Steam account · {}"', '"Konto Steam · {}"'),
            ('"Checking NVIDIA profile…"', '"Sprawdzanie profilu NVIDIA…"'),
            ('"NVIDIA driver profile not found"', '"Nie znaleziono profilu sterownika NVIDIA"'),
            ('"Ready to apply · {} MiB"', '"Gotowe do zastosowania · {} MiB"'),
            ('"Already configured"', '"Już skonfigurowane"'),
            ('"Waiting for driver confirmation"', '"Oczekiwanie na potwierdzenie sterownika"'),
            ('"Update failed · Select to retry"', '"Aktualizacja nieudana · Kliknij, aby ponowić"'),
            ('"Skipped · Select to apply"', '"Pominięto · Kliknij, aby zastosować"'),
            ('"In Steam · Update shortcut"', '"W Steam · Zaktualizuj skrót"'),
            (
                '"Launches the target executable directly from Steam"',
                '"Uruchamia grę bezpośrednio z poziomu Steam"',
            ),
            ('"Desktop shortcut"', '"Skrót launchera na Pulpicie"'),
            (
                '"Open Compatibility Launcher from your desktop"',
                '"Otwórz Compatibility Launcher z Pulpitu"',
            ),
            ('"Create problem report"', '"Utwórz raport problemu"'),
            (
                '"Save a private ZIP and show it in Explorer"',
                '"Zapisz prywatne archiwum ZIP i pokaż w Eksploratorze"',
            ),
            ('"Include latest save"', '"Dołącz najnowszy zapis gry"'),
            (
                '"Attach save and settings to next report"',
                '"Dołącz zapis i konfigurację do kolejnego raportu"',
            ),
            ('"Restore settings"', '"Przywróć ustawienia"'),
            ('"Browse automatic snapshots"', '"Przeglądaj automatyczne kopie zapasowe"'),
            ('"Reduce motion · Windows"', '"Ogranicz ruch · Windows"'),
            ('"Reduce motion"', '"Ogranicz animacje"'),
            ('"Open issue draft"', '"Otwórz szkic zgłoszenia"'),
        ]
        code = replace_optional(code, paint_pairs, "paint.rs")

    write_text(path, code)
    print("[OK] paint.rs: dodano kafelek DESKTOP_DIRECT i tlumaczenia")


NICHE_PL = {
    "aim_vignette": ("Winieta celowania", "Przyciemnia krawędzie obrazu podczas celowania."),
    "amd_leave_out": ("Wykluczenia shaderów Radeon", "Pomija wybrane zamienniki shaderów przeciw awariom misji na RX 9000."),
    "antilag2": ("AMD Anti-Lag 2", "Zmniejsza opóźnienie wejścia na kompatybilnych kartach Radeon."),
    "apu_workers": ("Wątki audio", "Używa dodatkowych wątków do przetwarzania dźwięku gry."),
    "arena_keep": ("Ponowne użycie bloków pamięci", "Zatrzymuje pamięć do ponownego użycia zamiast ciągłej alokacji."),
    "audio_buffer": ("Bufor dźwięku", "Dłuższy bufor zmniejsza trzaski, ale zwiększa opóźnienie audio."),
    "audio_gain": ("Wzmocnienie dźwięku", "Mnoży głośność dźwięku. Wartości powyżej 1 mogą przesterować głośne efekty."),
    "audio_priority": ("Priorytet dźwięku", "Nadaje przetwarzaniu dźwięku wyższy priorytet przy obciążonym CPU."),
    "audio_reverb": ("Pogłos", "Dodaje echo i odbicia pomieszczeń do dźwięku gry."),
    "background_fps": ("Limit FPS w tle", "Ogranicza liczbę kl./s, gdy aktywne jest inne okno."),
    "borderless": ("Nadpisanie ramki okna", "Wybiera okno bez ramki lub zwykłe, gdy tryb okna nie ma priorytetu."),
    "byte_views": ("Widoki bajtów", "Zmienia sposób odczytu pojedynczych bajtów z pamięci GPU przez shadery."),
    "card_budget": ("Budżet pamięci karty", "Ustawia budżet pamięci graficznej w MB. Zostaw zapas dla innych aplikacji."),
    "compile_async": ("Kompilacja w tle", "Przygotowuje shadery podczas rozgrywki, ograniczając zacięcia."),
    "compile_threads": ("Wątki kompilatora", "Określa liczbę wątków CPU budujących shadery jednocześnie."),
    "copy_in_place": ("Kopie w miejscu", "Ponownie wykorzystuje tę samą pamięć przy kopiowaniu danych graficznych."),
    "cpu_cores": ("Przydział rdzeni CPU", "Wybiera preferowanie szybkich rdzeni lub oddaje wybór systemowi."),
    "cpu_qos": ("Priorytet CPU", "Określa, jak mocno Windows priorytetyzuje proces gry."),
    "cull_first": ("Najpierw shadery widoczności", "Buduje najpierw shadery widoczności obiektów, aby ograniczyć migotanie."),
    "d3d12_background": ("Praca DirectX w tle", "Pozwala sterownikowi graficznemu przygotowywać zadania w tle."),
    "dark_edges": ("Ciemne krawędzie", "Steruje dodatkowym przyciemnieniem przy brzegach ekranu."),
    "kbm_controls": ("Mysz i klawiatura", "Włącza natywne sterowanie myszą i klawiaturą w grze."),
    "decoders": ("Dekoder danych gry", "Wybiera szybki lub starszy sposób rozpakowywania zasobów gry."),
    "defer_discards": ("Opóźnij odrzucanie zasobów", "Testowa poprawka ładowania świata. Na AMD budowa shaderów trwa ponad godzinę."),
    "defer_lists": ("Opóźnij listy poleceń", "Odkłada przetwarzanie paczek poleceń rysowania."),
    "depth_of_field": ("Głębia ostrości", "Rozmywa obiekty znajdujące się poza ostrością kamery."),
    "dlss_nr": ("Renderowanie neuronowe DLSS", "Przelicza oświetlenie po skalowaniu. Wymaga modelu i DLSS/DLAA. Eksperymentalne."),
    "dlss_nr_automask": ("Automaska postaci", "Wykrywa postacie, aby zastosować osobne ustawienia szczegółowości."),
    "dlss_nr_build": ("Wersja modelu neuronowego", "Wybiera model standardowy lub o niższej precyzji dla starszych kart."),
    "dlss_nr_intensity": ("Siła renderowania neuronowego", "Określa stopień mieszania obrazu modelu z oryginalną klatką."),
    "dlss_nr_model": ("Styl renderowania neuronowego", "Wybiera jeden z trzech modeli wyglądu powierzchni i oświetlenia."),
    "dlss_nr_network": ("Rozmiar sieci neuronowej", "A uruchamia pełną sieć. B zużywa mniej czasu GPU."),
    "dlss_nr_skin": ("Detale postaci (neuronowe)", "Ustawia poziom detali dodawanych postaciom wykrytym przez automaskę."),
    "dlss_nr_structure": ("Detale powierzchni (neuronowe)", "Określa ilość detali tekstur i materiałów dodawanych przez model."),
    "dlss_nr_tone": ("Oświetlenie neuronowe", "Reguluje wpływ modelu na lokalną jasność i tonację."),
    "dlss_unlocked": ("DLSS Unlocked", "Wyszukuje dodatek DLSS Unlocked. Własny folder ustaw w options.ini."),
    "ds_create": ("DualSense: przycisk Create", "Wybiera, który przycisk gry wysyła przycisk Create."),
    "ds_full_power": ("DualSense: pełna moc spustów", "Pozwala na pełną siłę efektów adaptacyjnych spustów."),
    "ds_haptics_band": ("DualSense: pasmo haptyki", "Steruje filtrowaniem częstotliwości dla efektów wibracji."),
    "ds_haptics_gain": ("DualSense: wzmocnienie wibracji", "Podnosi siłę wibracji kontrolera w decybelach."),
    "ds_haptics_layers": ("DualSense: warstwy efektów", "Łączy wiele warstw wibracji na kontrolerze."),
    "ds_lightbar": ("DualSense: kolor paska", "Używa koloru gry, wyłącza pasek świetlny lub ustawia stały kolor."),
    "ds_lightbar_idle": ("DualSense: pasek startowy", "Wybiera kolor światła przy uruchomieniu kontrolera."),
    "ds_pad": ("DualSense: tryb wejścia", "Wybiera sposób przekazywania wejścia z kontrolerów DualSense."),
    "ds_police_radio": ("DualSense: radio policyjne", "Kieruje dźwięk radia policyjnego na głośnik kontrolera."),
    "ds_ps5_drive": ("DualSense: efekty jazdy", "Włącza efekty jazdy z PlayStation na kontrolerze."),
    "ds_speaker": ("DualSense: głośnik pada", "Odtwarza obsługiwane dźwięki przez głośnik kontrolera."),
    "ds_speaker_gain": ("DualSense: głośność głośnika", "Zwiększa lub zmniejsza głośność głośnika pada w decybelach."),
    "ds_speed_limiter": ("DualSense: ogranicznik prędkości", "Włącza adaptacyjny opór ogranicznika prędkości na spustach."),
    "ds_touchpad": ("DualSense: panel dotykowy", "Zmienia mapowanie naciśnięć panelu dotykowego w grze."),
    "ds_trigger_rumble": ("DualSense: charakter spustów", "Wybiera wibracje lub wyraźny punkt oporu na spustach."),
    "ds_trigger_strength": ("DualSense: siła spustów", "Ustawia natężenie oporu adaptacyjnych spustów."),
    "ds_triggers": ("DualSense: adaptacyjne spusty", "Pozwala grze dynamicznie zmieniać opór spustów."),
    "dsp_thread": ("Wątek pogłosu audio", "Przetwarza pogłos pomieszczeń na osobnym wątku CPU."),
    "dynamic_depth_bias": ("Dynamiczna korekta głębi", "Koryguje głębię rysowania przeciw migotaniu bliskich powierzchni."),
    "exec_batch": ("Grupowanie poleceń GPU", "Wysyła polecenia graficzne w paczkach, odciążając CPU."),
    "fg_hudless": ("Generowanie klatek bez HUD", "Oddziela menu i HUD od generowanych klatek, zmniejszając artefakty."),
    "fg_min_fps": ("Minimalny bazowy FPS", "Ustawia najniższy bazowy FPS dla generowania klatek."),
    "fg_proxy": ("Równomierność klatek FSR", "Używa taktowania AMD dla generowanych klatek, redukując smużenie."),
    "fg_target": ("Docelowy FPS (z FG)", "Ustawia docelowy FPS z uwzględnieniem wygenerowanych klatek."),
    "first_draw": ("Buduj shadery w trakcie gry", "Określa, które shadery budują się przy pierwszym użyciu w grze."),
    "frame_cap": ("Limit klatek launchera", "Ustawia niezależny limit klatek na sekundę."),
    "fsr_fg_version": ("Wersja generowania klatek FSR", "Wybiera wersję technologii AMD FSR Frame Generation."),
    "gpu_debug": ("Diagnostyka GPU", "Włącza dodatkowe debugowanie grafiki. Może spowalniać grę."),
    "guards": ("Zabezpieczenia runtime", "Utrzymuje dodatkowe testy bezpieczeństwa podczas działania gry."),
    "hair_tile_shadows": ("Cienie włosów", "Uwzględnia włosy w kafelkowym renderowaniu cieni."),
    "hdr_auto": ("Automatyczny HDR Windows", "Włącza HDR w Windows na czas gry i przywraca stan po wyjściu."),
    "hdr_max_nits": ("Szczytowa jasność HDR", "Ustawia maksymalną jasność świateł w nitach zgodnie z ekranem."),
    "hdr_tonemap": ("Mapowanie tonów HDR", "Określa sposób dopasowania świateł i cieni do monitora."),
    "heap_first_lane": ("Poprawka wejścia do świata (AMD)", "Obejście shaderów przeciw awariom ładowania świata na RX 6000."),
    "heap_nonuniform": ("Poprawka przerywników (AMD)", "Koryguje odczyty shaderów przeciw awariom przerywników na RX 6000."),
    "host_dedupe": ("Usuwanie duplikatów CPU", "Unika powtarzania identycznej pracy na procesorze hosta."),
    "input_mix": ("Mieszanie wejścia", "Steruje alternatywną ścieżką łączenia źródeł sterowania."),
    "intel_mesh_rest": ("Zgodność siatek Intel Arc", "Zmienia rysowanie siatek, zapobiegając zawieszeniom na Intel Arc."),
    "interp_f16_fix": ("Poprawka precyzji 16-bit", "Naprawia błędy cieniowania przy mieszaniu wartości niższej precyzji."),
    "kept_auto_cap": ("Automatyczny limit tekstur", "Dopasowuje ilość danych tekstur zatrzymywanych w pamięci."),
    "kept_textures": ("Zatrzymane tekstury", "Ustawia ile MB tekstur wielokrotnego użytku trzymać w pamięci."),
    "launcher_language": ("Język launchera Frontier", "Wybiera język skryptowego launchera Frontier."),
    "leave_out": ("Wykluczenia shaderów", "Pomija zamianę shaderów podanych jako 16-znakowe identyfikatory hex."),
    "lens_flare": ("Flary obiektywu", "Wyświetla smugi i refleksy wokół jasnych źródeł światła."),
    "letterbox": ("Kinowe czarne pasy", "Steruje czarnymi pasami u góry i u dołu obrazu w przerywnikach."),
    "lumasharpen": ("Wyostrzanie luminancji", "Wyostrza krawędzie na bazie jasności. Wysokie wartości tworzą obwódki."),
    "memory_saver": ("Oszczędzanie pamięci", "Zmniejsza zużycie pamięci poprzez zatrzymywanie mniejszej liczby zasobów."),
    "mesh_counts": ("Liczniki siatek", "Przełącza na dokładne liczniki geometrii przy rysowaniu siatek."),
    "mesh_warm": ("Wstępne rozgrzewanie siatek", "Przygotowuje zadania rysowania siatek przed ich pierwszym użyciem."),
    "mixed_input": ("Mysz i pad jednocześnie", "Wł. pozwala używać pada i K+M razem. Wył. oddaje kontrolę padowi."),
    "mouse_confine": ("Zatrzymaj kursor w oknie", "Zapobiega wyjeżdżaniu kursora poza okno gry."),
    "movies": ("Filmy startowe", "Wybiera, które loga i filmy odtwarzają się przy starcie gry."),
    "no_live_quads": ("Zgodność wejścia do świata", "Modyfikuje grupy pikseli w wybranych shaderach przeciw awariom ładowania."),
    "nv_low_latency": ("NVIDIA Low Latency", "Ustawia tryb niskich opóźnień w profilu sterownika NVIDIA."),
    "nv_power": ("Tryb zasilania NVIDIA", "Nadpisuje profil zarządzania energią sterownika NVIDIA."),
    "nv_shader_cache": ("Cache shaderów NVIDIA", "Nadpisuje rozmiar pamięci podręcznej shaderów sterownika."),
    "nv_smooth_motion": ("NVIDIA Smooth Motion", "Steruje dodatkowymi klatkami generowanymi przez sterownik NVIDIA."),
    "nv_vsync": ("VSync sterownika NVIDIA", "Ustawia synchronizację pionową w profilu sterownika NVIDIA."),
    "nvapi_cvv": ("Bezpośredni zapis VRAM (NVAPI)", "Pozwala CPU pisać prosto do VRAM na obsługiwanych systemach RTX 20."),
    "opt_copy_batch": ("Grupowanie kopii pamięci", "Łączy operacje kopiowania pamięci GPU w paczki, zmniejszając narzut."),
    "opt_fast_heap_tables": ("Szybkie tablice zasobów", "Przyspiesza wyszukiwanie zasobów graficznych używanych przez shadery."),
    "opt_list_reuse": ("Ponowne użycie list poleceń", "Używa ponownie list poleceń rysowania, ograniczając alokacje."),
    "opt_release_held": ("Zwalnianie zasobów", "Zwalnia zasoby graficzne, gdy nie są już potrzebne."),
    "opt_view_mirror": ("Lustro widoków zasobów", "Utrzymuje drugą kopię widoków zasobów dla szybszego dostępu."),
    "opt_window_clip": ("Przycinanie do okna", "Ogranicza rysowanie do widocznego obszaru okna."),
    "owned_addons": ("Posiadane dodatki (DLC)", "Lista identyfikatorów ze sklepu dla zainstalowanych dodatków DLC."),
    "pacing_fps": ("Docelowy FPS (pacing)", "Ustawia docelową liczbę kl./s dla stabilizatora klatek."),
    "pad_hides_cursor": ("Ukryj kursor przy padzie", "Ukrywa kursor myszy podczas korzystania z kontrolera."),
    "pipeline_wait": ("Czas oczekiwania na potoki", "Czeka na gotowość pracy GPU w pełni lub przez określoną liczbę ms."),
    "plane_composite": ("Łączenie warstw obrazu", "Składa oddzielne warstwy obrazu w finalną klatkę."),
    "precompile": ("Kompiluj przed startem", "Przygotowuje potoki graficzne przed uruchomieniem. Start trwa dłużej."),
    "reflex2": ("Backend Reflex 2", "Wybiera implementację Frame Warp, gdy brak jawnego ustawienia."),
    "rr_rt_blend": ("Filtrowanie Ray Reconstruction", "Auto zachowuje filtr gry. Niższe wartości mogą ujawnić szum w odbiciach."),
    "rt_boot_cycle": ("Cykl RT przy starcie", "Przełącza tryb ray tracingu podczas uruchamiania gry."),
    "rt_experimental": ("Eksperymentalny ray tracing", "Włącza eksperymentalne zmiany oświetlenia mogące powodować błędy."),
    "rt_narrow_barriers": ("Synchronizacja ray tracingu", "Ogranicza czas oczekiwania innych zadań GPU na ray tracing."),
    "rt_q3_probes": ("Sondy oświetlenia Ultra", "Ustawia odstęp w pikselach między sondami. Mniejsze wartości obciążają GPU."),
    "screen_overlay": ("Nakładka ekranowa", "Wyświetla efekty nakładki gry nad sceną."),
    "shader_loop_limit": ("Limit pętli shaderów", "Ogranicza liczbę powtórzeń pętli w shaderach."),
    "shader_replace": ("Zamienniki shaderów", "Ręczne shadery z bin/shader-replace. Wył. tłumaczy wszystko natywnie."),
    "shadow_forms": ("Styl cieni", "Alt ładuje własne shadery z bin/shader-replace-alt, inaczej natywnie."),
    "stream_budget": ("Budżet strumieniowania", "Ustawia ilość pamięci w MB na strumieniowanie zasobów gry."),
    "stream_pool_12g": ("Pula strumieniowania 12 GB", "Steruje optymalizacją strumieniowania dla kart z 12 GB+ VRAM."),
    "system_checks": ("Testy startowe", "Uruchamia sprawdzenie systemu w Frontier przed startem gry."),
    "threads_auto": ("Automatyczna liczba wątków", "Dobiera liczbę wątków roboczych do posiadanego procesora."),
    "tiled_shadows": ("Cienie kafelkowe", "Wybiera zestawy cieni kafelkowych rysowanych przez grę."),
    "updates": ("Aktualizacje Frontier", "Wybiera kanał sprawdzania aktualizacji Frontier przy starcie."),
    "vehicle_camera": ("Kamera w pojeździe", "Nadpisuje preferencję kamery pojazdu w grze."),
    "vibrance": ("Nasycenie kolorów", "Zwiększa lub zmniejsza intensywność barw obrazu."),
    "view_distance": ("Zasięg widzenia", "Skaluje odległość rysowania obiektów. Domyślna wartość gry to 1.00."),
    "vignette": ("Winieta", "Przyciemnia narożniki obrazu."),
    "vram_limit": ("Limit pamięci VRAM", "Ogranicza procent pamięci wideo dostępnej dla gry."),
    "vram_priority": ("Priorytet powierzchni ekranu", "Trzyma bieżący obraz w VRAM przed teksturami przy braku pamięci."),
    "wave_lanes": ("Szerokość fali shaderów", "Wybiera liczbę wątków GPU działających razem w grupie."),
    "xma_pool": ("Pula buforów audio", "Ponownie używa buforów dekodowanego dźwięku, zmniejszając narzut."),
}


def patch_niche() -> None:
    if NO_PL:
        return
    path = SRC / "gui" / "niche.rs"
    code = read_text(path)
    matched = 0
    for key, (title, desc) in NICHE_PL.items():
        pat = re.compile(
            r'("' + re.escape(key) + r'"\s*=>\s*\(\s*")([^"]*)("\s*,\s*")([^"]*)("\s*,?\s*\))',
            re.DOTALL,
        )
        code, count = pat.subn(
            lambda m, t=title, d=desc: f"{m.group(1)}{t}{m.group(3)}{d}{m.group(5)}",
            code,
            count=1,
        )
        matched += count
    code = replace_optional(
        code,
        [('"Changes this Frontier setting in options.ini."', '"Zmienia to ustawienie Frontier w options.ini."')],
        "niche.rs",
    )
    write_text(path, code)
    print(f"[OK] niche.rs: przetlumaczono {matched}/{len(NICHE_PL)} opcji niszowych")


def patch_legacy_cache() -> None:
    if NO_PL:
        return
    path = SRC / "gui" / "legacy_cache.rs"
    code = read_text(path)
    code = replace_optional(
        code,
        [
            (
                '"Click again to delete {amount} old v0.5 cache"',
                '"Kliknij ponownie, aby usunąć {amount} starego cache v0.5"',
            ),
            ('"Old v0.5 cache · {amount}"', '"Stary cache v0.5 · {amount}"'),
            (
                '"Clean up old v0.5 shader cache · {amount}"',
                '"Wyczyść stary cache shaderów v0.5 · {amount}"',
            ),
            (
                '"Wait a moment, then click again to confirm"',
                '"Poczekaj chwilę i kliknij ponownie, aby potwierdzić"',
            ),
            ('"Cleaning old v0.5 shader cache"', '"Czyszczenie starego cache shaderów v0.5"'),
        ],
        "legacy_cache.rs",
    )
    write_text(path, code)
    print("[OK] legacy_cache.rs: przetlumaczono komunikaty")


def patch_window() -> None:
    if NO_PL:
        return
    path = SRC / "window.rs"
    code = read_text(path)
    code = replace_optional(
        code,
        [
            ('w!("Compatibility Launcher")', 'w!("Compatibility Launcher (PL)")'),
            ('w!("Select target executable")', 'w!("Wybierz plik wykonywalny gry")'),
            ('w!("Executables (*.exe)")', 'w!("Pliki wykonywalne (*.exe)")'),
            ('"Graphics device reset · Reconnecting"', '"Reset karty graficznej · Ponowne łączenie"'),
            (
                '"Display problem · Retrying with a fallback"',
                '"Problem z wyświetlaniem · Próba trybu awaryjnego"',
            ),
            ('"Could not open file picker"', '"Nie udało się otworzyć wyboru pliku"'),
            ('"Could not open the report folder"', '"Nie udało się otworzyć folderu raportu"'),
            ('"Could not open the settings file"', '"Nie udało się otworzyć pliku ustawień"'),
            (
                '"Could not open Windows Developer Mode settings"',
                '"Nie udało się otworzyć ustawień Trybu dewelopera Windows"',
            ),
            ('"Could not open your browser"', '"Nie udało się otworzyć przeglądarki"'),
            ('"Wait for the current operation"', '"Poczekaj na zakończenie bieżącej operacji"'),
            ('"Finishing operation…"', '"Kończenie operacji…"'),
            ('"Could not draw window · {e:#}"', '"Nie można narysować okna · {e:#}"'),
        ],
        "window.rs",
    )
    write_text(path, code)
    print("[OK] window.rs: przetlumaczono komunikaty okna")


if __name__ == "__main__":
    patch_discover()
    patch_desktop()
    patch_gui()
    patch_paint()
    patch_niche()
    patch_legacy_cache()
    patch_window()
    print("=== Wszystkie latki launchera zastosowane pomyslnie ===")
