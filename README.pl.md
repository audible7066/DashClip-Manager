# DashClip Manager

[English](README.md) · **Polski**

Przeglądanie nagrań z kamer Tesli prosto z pendrive'a lub z folderu na dysku: 4 lub 6 kamer naraz, kopiowanie całych
nagrań lub wyciętych fragmentów, usuwanie i odszyfrowywanie nagrań z własnego auta.

> Nieoficjalny program, niezwiązany z firmą Tesla.

![Okno programu](docs/window-pl.png)

![Zaawansowana edycja](docs/editor.png)

## Uruchomienie (Windows 10/11, 64-bit)

Pobierz `DashClip-Manager-Setup-….exe` z zakładki [Releases](https://github.com/audible7066/DashClip-Manager/releases)
i uruchom. Nie są potrzebne ani uprawnienia administratora, ani Python. Okno otwiera się w Edge lub Chrome, a program
kończy się sam po jego zamknięciu (trwające kopiowanie zostanie najpierw dokończone).

Instalator nie jest podpisany cyfrowo, więc Windows może pokazać „System Windows ochronił ten komputer”. Kliknij wtedy
„Więcej informacji”, a potem „Uruchom mimo to”. Sumy kontrolne plików są w `SHA256SUMS.txt`, a na GitHubie widać, jak
powstały.

Jeśli wolisz niczego nie instalować, rozpakuj ZIP z dopiskiem `portable` i uruchom `DashClip Manager.bat`.

Interfejs jest po polsku i po angielsku. Język zmienisz na ekranie startowym lub w górnym pasku.

**Ze źródeł:** mając Pythona 3.9 lub nowszego, pobierz repozytorium i kliknij dwukrotnie `DashClip.bat`. Na macOS i Linuksie
uruchom `python3 -m dashclip`. Odszyfrowywanie wymaga wtedy dodatkowego pakietu pycryptodome; program zaproponuje jego
pobranie, gdy będzie potrzebny.

## Obsługa

- **Źródło:** pendrive z folderem `TeslaCam` pojawia się sam. Folder na dysku może być całym `TeslaCam`, jednym
  zdarzeniem albo folderem z wieloma kopiami.
- **Zaznaczanie całości:** pole przy nagraniu na liście (Shift + klik: zakres).
- **Zaznaczanie fragmentu:** przeciągnij po górnym pasku osi czasu. Jasne uchwyty na końcach zaznaczenia zmieniają jego
  początek i koniec. Klik w pasek zaznacza całą minutę. Dokładnie ustawisz fragment klawiszami I (początek) i O (koniec)
  w miejscu odtwarzania.
- **Kopiowanie:** wybierasz kamery i folder. Podfoldery `SentryClips`, `SavedClips` i `RecentClips` zostają
  zachowane, razem z opisem i miniaturą zdarzenia.
- **Fragmenty** są wycinane bez ponownego kodowania, więc zachowują jakość i dane jazdy. Zaczynają się do ok. pół
  sekundy przed wskazanym miejscem, bo klip musi się zaczynać od klatki kluczowej. Każda kamera i każda minuta to
  nadal osobny plik, z dopiskiem `_fragment` i godziną przesuniętą do początku fragmentu.
- **Zaawansowana edycja:** składasz jeden film z ujęć z różnych kamer, w dowolnej kolejności. Wybierz kamerę, zaznacz
  fragment na osi czasu i kliknij „Dodaj do filmu”; kliknięcie ujęcia pozwala je zmienić, a przeciąganie zmienia
  kolejność. Klatki są kopiowane bez zmian zawsze, gdy to możliwe. W autach z Hardware 4 przednia kamera nagrywa większy
  obraz niż pozostałe, więc przy łączeniu ich trzeba wybrać: osobne pliki bez żadnej straty (domyślnie) albo jeden
  film, w którym przód zostaje oryginalny, a przekodowane są tylko pozostałe ujęcia. Na obraz można nanieść,
  każde osobno: datę, godzinę i nazwę kamery, dane jazdy (prędkość, bieg, kierunkowskazy, kierownicę, pedały,
  Autopilota) oraz współrzędne GPS; to zawsze oznacza przekodowanie. Program niczego nie przekodowuje bez pytania.
- **Ukryte dane:** auto zapisuje w nagraniach prędkość, położenie GPS i inne dane jazdy, a kopie je zachowują. Przy
  kopiowaniu i zapisie filmu możesz je usunąć, na przykład przed publikacją; obraz się nie zmienia, a plik `event.json`
  (zawiera miejsce zdarzenia) jest pomijany. Archiwum zawsze zachowuje wszystko.
- **Archiwum:** folder ustawiasz na ekranie startowym lub przyciskiem „Archiwum…” w górnym pasku. Na ekranie startowym
  widać też, ile miejsca zajmuje. „Archiwizuj zaznaczone…” zapisuje tam całe pliki. Nagrania, które już są w archiwum,
  są oznaczone na liście, także po otwarciu innego folderu, i można według tego filtrować. Lista plików archiwum jest
  trzymana w indeksie; po zmianach poza programem kliknij „Przebuduj indeks”. Plik uznajemy za zarchiwizowany, gdy
  zgadza się czas, kamera i dokładny rozmiar. Przed usunięciem program sprawdza same pliki i porównuje ich początek,
  środek i koniec.
- **Usuwanie:** „Usuń zaznaczone…” pokazuje najpierw, co zniknie i czy da się to cofnąć. Auto zapisuje osobny
  plik na każdą minutę z każdej kamery, więc 11 minut z 6 kamer to 66 plików. Z dysku komputera pliki trafiają do
  Kosza. Z pendrive'a (i każdego dysku z folderem `TeslaCam` w katalogu głównym) znikają trwale. Razem z ostatnim klipem
  zdarzenia znika jego opis i miniatura. Usunąć można tylko całe minuty.

| Klawisz | Działanie |
|---|---|
| Spacja | odtwarzanie / pauza |
| ← → | 5 sekund wstecz / dalej |
| , . | jedna klatka wstecz / dalej (przytrzymaj, aby przewijać; są też przyciski obok odtwarzania) |
| ↑ ↓ | poprzednia / następna minuta |
| Page Up / Page Down | poprzednie / następne nagranie na liście |
| 1–6, 0 | powiększ kamerę (przód, tył, lewy i prawy błotnik, lewy i prawy słupek) / wszystkie |
| I, O | początek / koniec fragmentu w tym miejscu |
| X | zaznacz bieżącą minutę |
| Delete | usuń zaznaczone (z potwierdzeniem) |
| E | 10 sekund przed zdarzenie |
| F | pełny ekran |

## Nagrania zaszyfrowane

Oprogramowanie Tesli od wersji 2026.20 potrafi szyfrować nagrania. Klucze wydaje Tesla właścicielowi auta, więc trzeba
się zalogować: „Odszyfruj nagrania…” otwiera okno ze stroną dashcam.tesla.com. Po zalogowaniu klipy odtwarzają się od
razu z pendrive'a, a przy kopiowaniu można zapisać odszyfrowane kopie.

**Stan:** logowanie i odszyfrowywanie działają na nagraniach z prawdziwego auta (grudzień 2026). Zgłaszając błąd, nie
dołączaj klipów ani tokenu.

Miniatur (`thumb.png`) i opisów zdarzeń (`event.json`) nie da się odszyfrować poza autem: w tych plikach auto nie
zapisuje danych potrzebnych do pobrania klucza. DashClip Manager robi więc miniaturę z filmu, a czas zdarzenia bierze
z nazwy folderu. Miejsce i powód zapisu pozostają nieznane, a odszyfrowane kopie nie zawierają tych dwóch plików.

Interfejs Tesli użyty do pobierania kluczy nie jest publicznie udokumentowany i może się zmienić.

## Prywatność i bezpieczeństwo danych

- Przeglądanie i kopiowanie nigdy nie zmieniają oryginałów. Usuwa je tylko „Usuń zaznaczone…”, po potwierdzeniu.
- Kopiowanie do folderu `TeslaCam`, z którego pochodzą nagrania, jest zablokowane.
- Istniejące pliki nie są nadpisywane: plik o tej samej nazwie i rozmiarze jest pomijany, a o innym rozmiarze dostaje
  dopisek `_2`.
- Obraz nie opuszcza komputera. Przy uruchomieniu program pyta GitHuba o nowszą wersję; można to
  wyłączyć na ekranie startowym. Poza tym łączy się z internetem tylko po Twoim kliknięciu: z Teslą (logowanie i klucze:
  do serwera trafiają identyfikator pliku, VIN i dane klucza z nagłówka), z pypi.org (dodatki) i z openstreetmap.org
  („Mapa”).
- Hasło wpisujesz wyłącznie na stronie Tesli. Token jest tylko w pamięci programu. Klucze już otwartych nagrań można
  zapamiętać w pliku `keys.bin`, zaszyfrowanym przez Windows dla Twojego konta, żeby te nagrania otwierały się później
  bez logowania; wystarczy odznaczyć to pole w oknie logowania, by ich nie zapisywać. Okno logowania ma własny profil
  przeglądarki i pamięta sesję Tesli; „Wyloguj z Tesli” usuwa ten profil i zapisane klucze.

Ustawienia, indeks archiwum, dodatki i profil logowania są w `%LOCALAPPDATA%\DashClip Manager`.

## Dla programistów

Serwer w Pythonie bez zależności, interfejs w czystym JavaScripcie. Testy:

```
pip install -r requirements-dev.txt
python -m unittest
```

| Plik | Zadanie |
|---|---|
| `library.py` | wyszukiwanie klipów i układanie ich w zdarzenia i przejazdy |
| `server.py`, `static/` | lokalny serwer (127.0.0.1, losowy klucz) i interfejs |
| `copying.py`, `cut.py`, `deleting.py` | kopiowanie, wycinanie fragmentów, usuwanie |
| `archive.py` | archiwum, jego indeks i porównywanie |
| `crypto.py`, `teslalogin.py` | odszyfrowywanie w locie, logowanie do Tesli |
| `mp4.py` | czas trwania, dane jazdy, klatki kluczowe |
| `system.py`, `extras.py` | funkcje Windows, dodatki |
| `installer/` | instalator dla Windows i wersja bez instalacji; buduje je workflow Release |
| `editing.py`, `join.py`, `h264.py` | filmy z kilku kamer: plan, łączenie, zestawy parametrów |
| `update.py` | pytanie GitHuba o najnowszą wersję |
| `i18n.py`, `static/pl.json` | teksty: angielski w kodzie, polski w tabeli |

## Źródła i licencja

[MIT](LICENSE). Program jest wzorowany na
[tesla-dashcam-recovery](https://github.com/Arquiteto/tesla-dashcam-recovery) (Arquiteto, MIT) i zawiera jego fragmenty.
Odszyfrowywanie powstało na podstawie opisu formatu z
[tesla-dashcam-decrypt](https://github.com/XGxF3/tesla-dashcam-decrypt) (XGxF3). Znaczenie danych jazdy opisuje
[teslamotors/dashcam](https://github.com/teslamotors/dashcam). Szczegóły są w
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Kod powstał z pomocą Claude (Anthropic).
