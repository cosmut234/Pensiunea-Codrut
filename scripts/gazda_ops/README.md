# Gazda pe Azure

[Meniul și asocierea proprietarei](../../SEO_AUTOMATION.md#botul-telegram) descriu pașii de pe telefon. Acest ghid acoperă instalarea din 15 decembrie 2026 pe serverul Linux al pensiunii.

## Activarea din 15 decembrie 2026

Versiunea `20e3d7dc8f57d8e0` a pornit la 15:59, ora României. Arhiva privată `gazda-52a1233866c9e94f.tar.gz` are suma SHA-256 `52a1233866c9e94fae9f1491e08351de8c0fb68494b7d22507825a6f90091c5a`. Manifestul instalat coincide cu pachetul local. Telegram a confirmat trimiterea meniului numai administratorului. Proprietara își activează accesul prin invitație și confirmare.

La instalare am comparat fișa comercială cu copia anterioară și am citit paginile publice în ambele limbi. Valorile au rămas identice. Prima schimbare comercială reală va actualiza și versiunea calculatorului de preț. Simulările au folosit copii. Nicio propunere GitHub nu a fost deschisă sau integrată la instalare.

Am verificat accesul analizei la fișa comercială, la cele trei scripturi montate în regim de citire și la profilul ChatGPT. Următoarea analiză programată după activare este luni, 21 decembrie, la 08:00 în România.

După activare, o probă cu baza temporară și livrarea Telegram oprită a parcurs meniul, un memento dictat în română pentru a doua zi la 09:00, o postare din două fotografii, reutilizarea unei imagini din album și închiderea sesiunii. Am folosit serviciile reale de generare, transcriere și citire cu voce. La ieșire am verificat că datele sesiunii au dispărut și că albumul separat al gazdei a rămas intact.

## Componente și acces

| Serviciu | Responsabilitate | Acces necesar |
| --- | --- | --- |
| `codrut-gazda.service` | Telegram, roluri, albume, voce, mementouri și cozi | Utilizatorul `codrut-notify`, acces la baza proprie, cheia Telegram și transcrierea Groq |
| `codrut-gazda-ai.socket` | O cerere separată pentru fiecare răspuns, interpretare sau analiză de imagini | `codrut-author` folosește profilul ChatGPT `.codex-gazda` în mod efemer, cu instrumentele oprite |
| `codrut-gazda-site.socket` | Verificare, sincronizare comercială și decizii asupra propunerilor săptămânale | `codrut-publisher` poate scrie fișa și primește cheia GitHub prin systemd |
| `codrut-seo.timer` | Raportul săptămânal de luni, ora 06:00 UTC | Fluxul editorial existent, în același profil ChatGPT cu botul |
| `codrut-analysis.socket` | Analiză cerută de administrator | Previzualizare privată, fără publicare |

Conversațiile private sunt asociate după identitatea expeditorului și a chatului. Fiecare probă primește un identificator distinct. La ieșire sunt eliminate mesajele încă în coadă, imaginile, datele de probă și acțiunile amânate ale acelei sesiuni. O propunere SEO este legată de conținutul raportului, ramură și versiunea exactă. Aprobarea cere și o bază neschimbată. La respingere se poate închide propunerea originală chiar dacă între timp s-au actualizat tarifele.

## Date, confidențialitate și limite

- La o postare în lucru, gazda poate spune prin text sau voce ce ar schimba. Modelul primește ultima variantă, observațiile recente și descrierile fotografiilor acceptate pentru acea postare. Butoanele „Mai scurt” și „Altă variantă” reiau schița de sub care au fost apăsate. „Am postat” închide toate variantele ei. Publicarea efectivă rămâne la gazdă.
- Mesajele redirecționate și capturile intră în fluxul privat. O cerere pentru alt turist începe fără conversația precedentă. Disponibilitatea se verifică în caiet. Modificările fișei comerciale cer acordul gazdei pe butonul dedicat.
- Fișierele private de configurare se află în `/etc/codrut-seo/`. Păstrează `chat.env`, `notify.env`, `telegram.token` și `github.token` în afara pachetului. Cele două credențiale sunt livrate prin systemd proceselor corespunzătoare. Profilul ChatGPT se află în `/var/lib/codrut-author/.codex-gazda`.
- Baza `/var/lib/codrut-gazda/gazda.sqlite` include poziția în fluxul Telegram, asocierea gazdei, starea meniului, preferințele, mementourile, operațiile în curs și fotografiile acceptate. SQLite folosește WAL. Baza și copiile sale sunt private.
- Gazda poate trimite fotografii sau documente JPEG/PNG de cel mult 2 MB pe imagine, în albume Telegram de cel mult 10 cadre. Din fotografiile Telegram se selectează cea mai mare variantă eligibilă. Albumul păstrează variantele acceptate fără expirare automată. Tratarea unui album mixt cu capturi este privată.
- Fotografiile și capturile ajung la modelul de analiză. Codex primește în directorul temporar numai imaginile cererii și schema răspunsului. Transcrierea trimite înregistrarea la Groq. Piper și FFmpeg fac citirea în română local pe server. Ascunde datele de identificare ale turiștilor înainte de trimitere. Clasificarea automată a imaginilor poate greși.
- Istoricul scurt și schițele pentru turiști expiră după 12 ore, răspunsurile de ascultat după o zi, ideile și schițele de postare după două zile. Referințele Telegram pentru o nouă încercare expiră după 30 de minute. O coadă restantă poate păstra date până la livrare. Expirările locale nu șterg mesajele din Telegram.
- Procesarea unei intrări și scrierea răspunsurilor sunt tranzacționale. O întrerupere după acceptarea mesajului de către Telegram, înaintea confirmării în SQLite, poate duce la o livrare repetată. GitHub și disponibilitatea publică a paginilor sunt verificate separat. Verificarea domeniului public nu măsoară indexarea în Google.

## Verificarea unui PR SEO după următoarea instalare

În modul de publicare, Playwright deschide copia izolată a fiecărei pagini HTML schimbate, la 390 × 844 px. Captura JPEG include pagina întreagă. Raportul păstrează suma SHA-256 a fotografiei și a fișierului HTML deschis în browser. O schimbare a paginii în timpul verificării oprește pregătirea PR-ului.

Administratorul primește capturile înaintea raportului și a butoanelor de decizie. Paginile prea lungi pentru o fotografie Telegram ajung ca document JPEG. Dacă o captură lipsește, redeschide raportul cu `/raport`. Aprobarea cere confirmarea livrării fiecărei imagini și potrivirea tuturor paginilor cu versiunea din GitHub. Un raport fără modificări HTML se poate aproba fără capturi.

După integrare, verificarea fiecărui URL începe după 30 de secunde și se poate relua după repornire. Botul trimite URL-ul canonic la IndexNow doar când răspunsul public este HTTP 200, conținutul corespunde versiunii aprobate și cheia de la `/indexnow.txt` este validă. Dacă pagina întârzie, după aproximativ 41 de minute administratorul primește rezultatul. Confirmarea IndexNow indică primirea cererii. Indexarea efectivă depinde de motorul de căutare.

## Colectarea Trends după următoarea instalare

Timerul păstrează starea de activare de pe server. Când este activ, pornește luni și joi la 07:30 în fusul Europe/Bucharest. Fiecare rulare poate cere un singur lot pentru „cazare bran” și „cazare moieciu”. O rotație completă durează cel puțin 14 zile și acoperă seriile zilnice, seriile săptămânale și interogările asociate fiecărui termen. Calendarul sezonier rămâne un reper editorial.

După o limitare HTTP 429, colectorul așteaptă 4, 8 sau 16 zile în funcție de numărul eșecurilor consecutive. Respectă o pauză mai lungă dacă furnizorul o cere. SerpApi poate prelua un lot într-o rulare ulterioară dacă există acces gratuit. Raportul săptămânal și analiza la cerere citesc local seriile, exporturile CSV și ultimul flux național salvat. Verifică data ultimei observații înainte să interpretezi rezultatul.

Pachetul montează în regim de citire colectorul, validatorul și instrucțiunile editoriale. Reperul de 200–350 de cuvinte ajută redactarea. Raportul trebuie să respecte structura, să folosească fapte verificate și să încapă în limita tehnică de 64.000 de octeți UTF-8. La revenire se restaurează configurațiile anterioare ale serviciilor și timerului.

## Verificare și instalare

Pachetul este destinat serverului Azure existent, cu Ubuntu x86-64, Python 3.12, serviciile de analiză, conturile Linux, Node, Codex și mediul de verificare Chromium deja instalate. Modelul de voce și pachetele Python au verificări SHA-256. Directorul de destinație al arhivei trebuie să fie în afara site-ului.

Pentru testele locale pe Windows folosește un mediu Python cu pachetele din [requirements.txt](../../requirements.txt), Node, Edge și Playwright. Probele din browser folosesc copii temporare ale site-ului.

```powershell
.\.venv-check\Scripts\python.exe -B -m unittest discover -s scripts -p "test_*.py"
node scripts/verify-site.mjs
$env:NODE_PATH = Join-Path $env:LOCALAPPDATA 'CodrutWeeklySEO\node_modules'
node --test scripts/test-seo-mobile.cjs
.\.venv-check\Scripts\python.exe -B scripts/qa_gazda_browser.py
.\.venv-check\Scripts\python.exe -B scripts/gazda_ops/build.py "$env:LOCALAPPDATA\CodrutGazda\releases"
```

Transferă arhiva în spațiul privat al serverului și compară suma SHA-256 afișată la construcție. Extrage într-un director nou, aflat sub controlul administratorului. Din directorul extras rulează comenzile următoare ca root. Pregătirea instalează mediul separat și verifică pachetul. Proba folosește propriile socketuri și o bază temporară. Face doar citiri din Telegram și de pe site și o cerere reală de generare pentru salut.

```bash
sha256sum --quiet -c SHA256SUMS
bash scripts/gazda_ops/bootstrap.sh
release=/opt/codrut-gazda/releases/$(sha256sum SHA256SUMS | cut -c1-16)
python3 -B "$release/scripts/gazda_ops/preflight.py" --check
```

După acordul proprietarului, cu analiza și publicarea în repaus, pornește schimbarea. Notează directorul indicat prin `Rollback source`. Activarea salvează starea anterioară și instalează configurații systemd pentru verificatoarele incluse în pachet. Păstrează scripturile originale de analiză pe disc.

```bash
bash "$release/scripts/gazda_ops/activate.sh" --activate
systemctl is-active codrut-gazda.service codrut-gazda-ai.socket codrut-gazda-site.socket codrut-analysis.socket
systemctl show -p NRestarts -p ActiveState codrut-gazda.service
systemctl list-timers codrut-seo.timer codrut-trends.timer
journalctl -u codrut-gazda.service -n 25 --no-pager
```

Serviciul vechi `codrut-notify.service` trebuie să rămână oprit. La prima pornire migrarea refuză operații vechi neterminate și conturi necunoscute. O lipsă de credite sau o autentificare expirată poate afecta simultan conversațiile și analiza. Pentru reconectare, folosește profilul indicat în [documentația analizei](../../SEO_AUTOMATION.md).

## Copii și revenire

Starea serviciului anterior este în `/opt/codrut-gazda/before.09ldVLhK`. Prima copie a aplicației activate este `/var/lib/codrut-gazda/copie-20261215T140104Z.sqlite`. Am restaurat-o într-un director temporar, am verificat integritatea bazei, am deschis toate cele patru fotografii și le-am comparat amprentele SHA-256 cu originalele. Copia surprinde momentul activării. Pentru a salva datele ulterioare, creează o copie nouă.

Pentru o copie completă în timpul funcționării, rulează ca root pe server. Copia include fotografiile și mementourile. Păstrează o copie criptată în afara mașinii dacă ai nevoie de recuperare la pierderea serverului.

```bash
base=/opt/codrut-gazda
cd "$base/current/scripts"
copy=/var/lib/codrut-gazda/copie-$(date -u +%Y%m%dT%H%M%SZ).sqlite
runuser -u codrut-notify -- "$base/env/bin/python" -B -m gazda --backup "$copy"
```

Pentru a reveni la serviciul anterior folosește exact directorul copiei acelei activări. Verifică mai întâi dacă există o publicare în curs. Scriptul restaurează serviciile și permisiunile. Valorile comerciale publicate și baza nouă se păstrează. Verifică separat operațiile, mementourile și poziția Telegram înainte de a refolosi o bază mai veche.

```bash
# Doar pentru revenirea la instalarea anterioară activării din 15 decembrie 2026
backup=/opt/codrut-gazda/before.09ldVLhK
sudo bash /opt/codrut-gazda/current/scripts/gazda_ops/rollback.sh "$backup"
```
