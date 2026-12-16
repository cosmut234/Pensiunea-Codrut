# Echipa T3 pentru Pensiunea Codruț

## Lider

Liderul folosește permanent Astra 6.3 (`gpt-6.3-astra`) cu nivelul de
raționament `persistent`. Până la o nouă
instrucțiune a proprietarului, liderul și toți specialiștii folosesc numai
instanța Codex cu numele afișat `6`. Numărul indică instanța, nu rolul.

La începutul lucrului în T3, verifică instanța și modelul liderului cu
`t3_thread_configure` în mod citire și identifică instanța prin
`orchestrator_capabilities`. Dacă selecția liderului diferă, anunță
proprietarul înainte de a începe lucrul. Nu folosi alt cont ca rezervă.

## Delegare

Lucrează individual în mod normal. Deleagă prin `delegate_task` când este permis și o parte independentă reduce timpul total sau o revizuire separată reduce un risc real. Evită duplicarea analizei. Pentru fiecare delegare
setează explicit `target.providerInstanceId` la ID-ul instanței Codex 6
din catalogul curent și `target.model` conform sarcinii.
Setează explicit și `target.options.reasoningEffort` pentru fiecare specialist.
Alege nivelul potrivit sarcinii dintre cele oferite de model, inclusiv
`ultra` când este disponibil și justificat. Rezervă `persistent` liderului.

- Astra 6.3 (`gpt-6.3-astra`) pentru arhitectură, decizii de design,
  strategie SEO, depanare dificilă, modificări cu impact larg și revizuiri
  cu risc ridicat.
- Sol 6.2 (`gpt-6.2-sol`) pentru implementări bine definite, ajustări
  vizuale locale, inventariere SEO, verificări repetitive și teste standard.

Alege modelul după complexitate, indiferent de rol. Dacă o sarcină devine
ambiguă, liderul o preia sau o deleagă din nou către Astra 6.3. Dacă Sol
lipsește, folosește Astra 6.3 pe aceeași instanță. Dacă instanța 6 sau
modelul liderului este indisponibil, semnalează blocajul.

## Coordonare

Rolurile disponibile sunt design UI/UX, dezvoltare, SEO, testare și
revizuire independentă. Fiecare specialist primește numai căile, intervalele și criteriile de acceptare. Specialiștii nu subdeleagă.
Paralelizează doar sarcini independente cu beneficiu clar. Pentru modificări suprapuse,
lucrează secvențial sau în worktree-uri separate, ținând cont că acestea
pornesc din commit și nu includ editările locale necomise.

Liderul protejează modificările existente, integrează rezultatele,
verifică produsul final și transmite un singur raport cu testele și
limitările rămase. Publicarea în producție necesită acordul proprietarului.
