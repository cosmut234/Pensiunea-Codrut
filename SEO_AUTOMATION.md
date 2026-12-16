# Analiza săptămânală pentru Pensiunea Codruț

Luni la 06:00 UTC (08:00 iarna, 09:00 vara în România), timerul `codrut-seo.timer` de pe Azure rulează analiza cu abonamentul ChatGPT și propune un PR din `auto/seo-YYYY-MM-DD` către `master`. Calculatorul personal poate rămâne oprit. Administratorul aprobă propunerile. Raportul singur este un rezultat valid. Doar apăsarea butonului de aprobare cere integrarea pe GitHub.

[Raport de funcționare](reports/functionare.md)

## Azure, configurația activă

- Serverul folosește un mediu privat în `/opt/codrut-seo`. Analiza folosește [Codex CLI](https://learn.chatgpt.com/docs/non-interactive-mode) autentificat separat prin ChatGPT. Se aplică limitele abonamentului. Codex primește date și texte extrase, fără unelte de terminal sau acces la checkout, cheia Google ori tokenul GitHub. Răspunsul structurat este validat înainte de scriere.
- Google poate folosi o singură adresă de serviciu, chiar dacă proprietarii au conturi diferite. Acordă **Restricted** în Search Console și **Viewer** în GA4 la nivelul proprietății. Scriptul găsește singur domeniul și proprietatea GA4 prin ID-ul de măsurare confirmat. Sunt necesare Search Console API, Analytics Data API și Analytics Admin API pentru detectare.
- Dacă GA4 spune că adresa nu corespunde unui cont Google, verifică dacă ai copiat exact câmpul `client_email`. Pentru un cont nou, [comunitatea Google Analytics](https://support.google.com/analytics/thread/431700589/service-accounts-created-after-april-23-2025-cannot-be-added-to-ga4-properties?hl=en) recomandă să reîncerci peste câteva ore. În [Google Analytics](https://analytics.google.com/analytics/web/) alege proprietatea pensiunii → Administrator → Gestionarea accesului la proprietate → **+** → Adaugă utilizatori → **Viewer**. Debifează notificarea prin e-mail. La următoarea rulare, verifică în jurnal dacă apare `ga4 ok`.
- Cheile sunt păstrate numai pe server în `/etc/codrut-seo/` cu acces root. Sunt acceptate `google.json` sau separat `gsc.json` și `ga4.json`. Fișierele opționale `gsc-site` și `ga4-property` pot seta explicit identificatorii. Reînnoiește `github.token` înainte de expirare cu acces numai la acest repository, Contents și Pull requests cu citire și scriere.
- Ultima colectare este în `/var/lib/codrut-seo/data/weekly_snapshot.json`. Istoricul se păstrează în `/var/lib/codrut-seo/reports/`. Rapoartele din PR-uri sunt publice. Datele brute și configurația privată rămân pe VPS.
- Codul instalat și skill-ul sunt copii verificate, separate de repository-ul public. Fișa din `/opt/codrut-seo/app/data/pensiune_facts.json` și cea din `/var/lib/codrut-seo/data/` indică același fișier din `/opt/codrut-seo/app/facts/`. Doar acest director de date al aplicației este modificabil de bot. Skill-ul instalat este `/opt/codrut-seo/app/data/SKILL.md`, iar scripturile de colectare, validare și cele din `scripts/vps/` sunt în `/opt/codrut-seo/app/scripts/`. După schimbări de dependențe npm, actualizează și copiile verificate din `deps/` și `setup/build/`. Testele folosesc Chromium într-o copie temporară izolată fără internet.

Comenzi de administrare pe VPS

```bash
sudo systemctl list-timers codrut-seo.timer
sudo journalctl -u codrut-seo.service -n 40 --no-pager
sudo systemctl disable --now codrut-seo.timer  # pauză
sudo systemctl enable --now codrut-seo.timer   # reactivare
sudo systemctl start codrut-seo.service        # rulare manuală, poate deschide PR
```

Dacă sesiunea ChatGPT expiră, rulează `sudo -Hu codrut-author env CODEX_HOME=/var/lib/codrut-author/.codex-gazda /opt/codrut-seo/bin/codex login --device-auth` prin SSH și confirmă în browser. Botul și analiza săptămânală folosesc acest profil comun pe Azure. Nu copia fișiere de autentificare în GitHub. Dacă o creare de PR eșuează după push, verifică ramura existentă. Scriptul refuză suprascrierea ei.

## Alternativă GitHub Actions cu API, dezactivată implicit

Oprește mai întâi timerul de pe VPS. Activează variabila repository `ENABLE_OPENAI_API=true` numai dacă dorești să folosești [Codex Action](https://github.com/openai/codex-action) cu facturare API separată.

1. În [Google Cloud](https://console.cloud.google.com/apis/library) creează sau selectează un proiect. Activează **Google Search Console API** și **Google Analytics Data API**. În **IAM & Admin → Service Accounts** creează un cont fără rol de administrator, apoi **Keys → Add key → Create new key → JSON**. Păstrează fișierul în afara repository-ului.
2. Adaugă adresa `client_email` din JSON la proprietatea corectă în [Search Console](https://support.google.com/webmasters/answer/7687615) prin **Settings → Users and permissions → Add user → Restricted** și în [GA4](https://developers.google.com/analytics/devguides/reporting/data/v1/quickstart) prin **Admin → Property access management → + → Add users → Viewer**.
3. În [GitHub → Settings → Secrets and variables → Actions](https://github.com/cosmut234/Pensiunea-Codrut/settings/secrets/actions) alege **New repository secret** pentru fiecare rând.

| Secret | Valoare |
| --- | --- |
| `PUBLIC_PENSIUNE_FACTS_JSON` | Fi?a verificat?, limitat? la informa?ii publice despre pensiune. Exclude datele personale, cheile ?i modific?rile programate. |
| `OPENAI_API_KEY` | [Cheie API OpenAI](https://platform.openai.com/api-keys) cu acces și buget API. Necesară pentru Codex în Actions. |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Tot conținutul JSON original, inclusiv acoladele. Se folosește pentru ambele API-uri Google. |
| `GSC_SITE_URL` | Identificatorul exact al proprietății, de exemplu `sc-domain:pensiuneacodrut.com` sau `https://pensiuneacodrut.com/` pentru prefix URL. |
| `GA4_PROPERTY_ID` | Numărul din **Admin → Property details**, diferit de codul de măsurare care începe cu G-. |

4. În [Settings → Actions → General](https://github.com/cosmut234/Pensiunea-Codrut/settings/actions) permite acțiunile GitHub și `openai/codex-action`, bifează **Allow GitHub Actions to create and approve pull requests** și salvează. [Permisiunea GitHub](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository#preventing-github-actions-from-creating-or-approving-pull-requests) permite crearea PR-ului. Workflow-ul nu îl aprobă și nu face merge.
5. După integrarea fișierelor în `master`, pornește **Actions → Weekly SEO → Run workflow → master**. Verifică raportul, eventualele schimbări de pagină și datele comerciale înainte de merge. Doar rapoartele integrate intră în istoricul următoarelor rulări.

## Ce verifici

- Site static pe Netlify, HTML la rădăcină, rute curate prin `_redirects`, componente comune în CSS și JS. Nu există un build general. Verificările sunt `npm run build:css`, `npm test`, `node --test scripts/test-repository.mjs` în clonele Git și cele două teste Playwright de analytics și atribuire. Dacă o verificare eșuează, nu se deschide PR.
- După editarea manuală a fișei rulează `python scripts/sync_site_facts.py`. Scriptul recalculează exemplele, actualizează tarifele, orele și sejurul minim și verifică site-ul. Pentru alte condiții adaptează manual textele. Skill-ul citește doar faptele confirmate. Validarea automată verifică structura și câteva date critice. Revizia umană rămâne necesară pentru sensul textului.
- [GSC](https://developers.google.com/webmaster-tools/v1/searchanalytics/query) și [GA4](https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport) citesc 28 de zile până ieri. Ultimele date pot fi provizorii. GSC marchează pozițiile 5–20 sau minimum 100 de impresii cu CTR sub 2%. GA4 filtrează Organic Search. Formularul trimite doar „availability_form_complete”, iar clicul direct trimite „click_whatsapp”. În datele istorice anterioare schimbării pot apărea ambele la aceeași trimitere.
- O sursă neconfigurată sau indisponibilă apare ca `not_configured` sau `unavailable`. Snapshotul și CSV-urile sunt ignorate de Git. Datele agregate pot fi citite de Codex, iar raportul și jurnalul Actions sunt vizibile celor cu acces la ele. Nu introduce date personale. Regulile Netlify redirecționează accesul public la date și rapoarte, fără a limita vizibilitatea pe GitHub.

## Botul Telegram

Botul **Gazda** rulează pe Azure ca `codrut-gazda.service`. Detaliile despre instalare, copiere și revenire se află în [Ghidul de operare](scripts/gazda_ops/README.md).

### Cum îi dai acces mamei tale

1. Alege **🧪 Probează meniul**. Încearcă o poză, o captură fictivă, un mesaj vocal și o schimbare de preț. Proba are o copie a tarifelor și patru fotografii de început. Confirmările din probă modifică doar copia ei.
2. Apasă **Încheie proba** în mesajul de început al probei. Administratorul se poate întoarce și cu `/gata`. Se șterg datele de probă din aplicație. Mesajele deja primite rămân în Telegram.
3. Alege **🔗 Invită gazda**. Copiază invitația și trimite-o doar mamei tale. Ea deschide legătura și apasă butonul de pornire din Telegram. Invitația e valabilă 15 minute și poate fi folosită o singură dată.
4. Verifică împreună cu ea numele din cerere și apasă **Este mama mea**. Dacă solicitarea vine de la altcineva, apasă **Refuză** și emite o invitație nouă. Asocierea se păstrează la repornire.

### Pentru gazdă

| Ce dorește | Ce poate face pe telefon |
| --- | --- |
| O postare | Trimite o fotografie sau un album de până la 10 fotografii. Botul alege prima poză și scrie un singur text. **Mai scurt**, **Altă variantă** și **Ascultă** o ajută să îl ajusteze. |
| O idee fără să facă fotografii | Alege **Vreau o idee** sau **Din pozele mele**. **Am postat** reduce prioritatea fotografiei timp de 14 zile. |
| Un răspuns către un turist | Alege **Răspund unui turist**, apoi dictează, scrie sau trimite o captură. Verifică în caiet, copiază răspunsul și trimite-l chiar ea pe WhatsApp. |
| Un memento | Poate spune „Amintește-mi mâine la nouă dimineața să cumpăr cafea”. Botul îl programează imediat și îi arată ziua, ora și ce are de făcut. Îl poate anula din **Renunță** sau din **De ținut minte**. Acolo poate pune și ideile pe pauză. |
| O schimbare pe site | Alege **Tarife și reguli**, spune ce se schimbă și de când. Verifică valoarea veche și propunerea. Doar **Da, schimbă pe site** confirmă schimbarea, în cel mult zece minute. |

Sunt editabile tarifele de pornire pentru camerele duble și de familie, orele de sosire și plecare, șederea minimă la închirierea integrală și termenul de anulare. Modificările programate se aplică la miezul nopții în România. Pentru o modificare viitoare, anularea este disponibilă în listă până începe actualizarea.

Botul scrie propuneri. Gazda trimite mesajul ori publică postarea. Inițiativele botului apar la intervale aleatorii de 48–72 de ore, între 10:00 și 18:30 în România, cu amânare dacă serviciul e indisponibil. Mementourile rămân active și când ideile sunt pe pauză.

### Administrare și date

Administratorul primește raportul săptămânal. **Aprobă integrarea** verifică propunerea și o integrează în `master`, iar **Respinge** o închide. **Analiză acum** generează o previzualizare privată, fără publicare. În timpul probei mesajele administrative așteaptă revenirea la meniul de administrare.

Salvarea tarifelor folosește un proces separat, cu verificarea paginilor românești și engleze, a calculatorului și a regulilor. În GitHub intră numai fișierele publice care s-au schimbat. Botul verifică paginile servite turiștilor înainte de a anunța că modificarea este vizibilă.

Înainte de trimitere, acoperă în capturi numele, telefoanele, datele de plată și alte detalii private. Imaginile ajung la modelul de analiză, iar înregistrările vocale sunt transcrise de Groq. Citirea cu voce se face local pe Azure. Capturile identificate drept conversații și înregistrările vocale nu intră în album. Telegram își păstrează propriul istoric. Detaliile despre stocare și limite sunt în ghidul de operare.

## Google Trends și import manual

În timpul unei limitări Google se poate folosi [SerpApi](https://serpapi.com/google-trends-api) cu [planul gratuit](https://serpapi.com/pricing). Pe VPS, cheia opțională se păstrează într-o singură linie `SERPAPI_KEY=...` în `/etc/codrut-seo/serpapi.env`, accesibilă doar root (0600). Pe Windows se poate folosi variabila de mediu cu același nume, iar în Actions un secret. Se transmit termenii turistici publici, țara și intervalul. Nu se trimit rapoarte sau date din Search Console și GA4. Înainte de căutări, scriptul verifică prin [Account API](https://serpapi.com/account-api) că planul e activ, gratuit și are căutări disponibile. În caz de eroare renunță la această sursă. Cu cache persistent se permit cel mult 150 de încercări în 31 de zile. Un runner nou nu păstrează contorul local.

Pe Azure, `codrut-trends.timer` verifică o dată pe zi, la 07:30 ora României, ce lipsește. O rulare cere cel mult un lot. Prioritatea alternează între serii zilnice, săptămânale și căutări asociate, cu cele mai vechi primele. Acoperirea poate fi parțială. Nu pornește Codex și nu publică nimic. Un marcaj zilnic previne repetarea. Analiza de luni și rapoartele la cerere citesc seriile și fluxul Trends salvate, fără cereri suplimentare către SerpApi. Seriile zilnice devin eligibile după trei zile, cele săptămânale și căutările asociate după șapte. La 429, 403 sau cotă epuizată, pauza salvată pe disc crește de la 6 la 12 și apoi 24 de ore, respectând și un eventual `Retry-After` mai lung. Verifică starea cu `sudo journalctl -u codrut-trends.service -n 12 --no-pager` și următoarea rulare cu `systemctl list-timers codrut-trends.timer`.

Fiecare lot primit este salvat în `data/trends_cache.json`. Colectorul păstrează fiecare serie întreagă cu originea și ultima observație. Dintre un CSV și o serie automată alege seria cu ultima observație mai recentă. Datele zilnice mai vechi de 7 zile, seriile săptămânale mai vechi de 16 zile și căutările asociate mai vechi de 8 zile sunt marcate `stale`. Comparațiile zilnice expirate sunt eliminate. Câmpul `missing_or_stale` arată exact ce lipsește. Fișierele locale de cache sunt ignorate de Git. Pe un runner GitHub nou istoricul local lipsește.

Separat, [fluxul public Google Trends România](https://trends.google.com/trending/rss?geo=RO) este verificat la verificarea de dimineață pe Azure. În `data/trending_now_ro.json` se păstrează doar titlurile relevante din ultimele șapte zile. Fluxul este o selecție națională de subiecte de moment. Istoricul pe termen, comparațiile 30/90 de zile și căutările asociate necesită în continuare datele dedicate.

[TrendsPy](https://pypi.org/project/trendspy/) solicită serii săptămânale pe trei ani, 187 de zile pentru comparații 30/90 cu perioada precedentă (7 zile de rezervă pentru întârzieri) și căutări asociate pe 90 de zile. Indicii sunt relativi per cerere. Procentele rămân `null` dacă mai puțin de jumătate din zilele unei perioade au scor pozitiv. Datele de vacanță de tip `season` sunt repere de căutare orientative.

Dacă Google limitează cererile, exportă din [Google Trends România](https://trends.google.com/trends/explore?geo=RO) graficul de interes în timp. Salvează CSV UTF-8 în `data/trends_manual.csv` sau fișiere `data/trends_manual*.csv`. Folosește antet Day/Zi sau Week/Săptămână, date ISO și câte o coloană per termen. Pentru Actions poți pune conținutul unui export în variabila opțională **Settings → Secrets and variables → Actions → Variables → TRENDS_MANUAL_CSV**. Înlocuiește exporturile vechi. Importul completează numai seriile lipsă și păstrează perioada originală. Nu recreează căutări asociate.

## Windows

Din rădăcina proiectului, cu Python 3.13+ în PATH, poți rula doar colectarea chiar înainte de primul commit. Scriptul creează un mediu Python în `%LOCALAPPDATA%\CodrutWeeklySEO`. Pentru datele private setează variabilele Google în mediul contului care rulează scriptul, fără a pune cheia în argumente.

```powershell
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File .\scripts\run_weekly_seo.ps1 -CollectOnly
```

Pentru analiza completă instalează Git, Node.js 24 cu npm, Edge și Codex CLI autentificat. Fără opțiuni, scriptul lucrează într-o clonă a ultimului commit local și afișează directorul de revizie. Cu `-Publish` folosește `origin/master` la zi și deschide PR după verificări. Este nevoie și de GitHub CLI autentificat prin `gh auth login`, drepturi de push pe ramuri și identitate Git configurată. Clonele rămân local pentru revizie.

În Task Scheduler alege **Weekly → Monday**, sub același cont, cu programul `powershell.exe` și argumentele `-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File "%USERPROFILE%\Desktop\PROIECTE\pensiuneacodrut\scripts\run_weekly_seo.ps1" -Publish`. Alege un singur programator pentru publicare ca să eviți rulări Codex duble.

## Întreținerea site-ului și verificarea locală

- HTML-ul public se află la rădăcină. Schimbă versiunea din URL când modifici un CSS sau JS. Testează meniul cu tastatura, rezervarea, galeria, tipărirea și paginile fără JavaScript. Verifică separat animațiile și preferința pentru mișcare redusă.
- Rulează `npm ci`, `npm run build:css`, `npm test` și `node --test scripts/test-repository.mjs`. Ultimul test folosește indexul Git. Adaugă resursele noi în index înainte de verificare. Pentru capturile editoriale rulează `node scripts/test-seo-mobile.cjs` cu Playwright disponibil prin NODE_PATH și Edge instalat pe Windows.
- Tailwind scanează HTML-ul de la rădăcină. CLI-ul folosit aici nu încarcă o configurație PostCSS separată. Nicio pagină curentă nu încarcă `dist/output.css`. Build-ul suprascrie copia istorică urmărită de Git. Folosește o clonă temporară pentru build și evită includerea accidentală a rezultatului în commit. Verificatorul VPS compară ambele manifeste npm înainte de compilare. Coordonează schimbările de dependențe cu actualizarea mediului de verificare.
- Verificarea resurselor acoperă img, fonts și vendor. Înainte de a retrage un fișier verifică URL-urile construite dinamic, variantele responsive, partajările externe și istoricul Git. Păstrează originalele și campaniile în afara rădăcinii publice. Verifică extragerea arhivei și amprentele SHA-256 înainte de curățare.
- Revizia Windows copiază fișa locală ignorată de Git, CSV-urile Trends manuale și cele două cache-uri în clona de lucru. Doar cache-urile Trends sunt copiate înapoi. Păstrează clonele private. Nu publica directorul de revizie ca site.
- Vechea infrastructură Telegram rămâne necesară pentru revenirea prin `scripts/gazda_ops/rollback.sh`. Verifică restaurarea serviciilor într-un mediu separat înainte de retragere. Testele locale cu servicii simulate nu confirmă starea Azure.
