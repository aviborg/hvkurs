# Bidra till Hemvärnets kurskatalog

Tack för att du vill bidra! Du kan rapportera fel, föreslå förbättringar,
förbättra dokumentationen eller skicka ändringar i en pull request.

## Rapportera fel eller föreslå funktioner

Du kan rapportera fel direkt på webbplatsen med **Markera fel** på en kurs
eller ett kurstillfälle, eller **Rapportera fel på webbsidan** högst upp på sidan.

På GitHub kan du också skapa ett ärende själv. Sök gärna bland befintliga ärenden först. Skapa sedan ett ärende och använd
mallen för felrapport, funktionsförslag eller **Fel i kursinnehåll**.
Använd den sistnämnda för faktafel i kursbeskrivningar och ange gärna kurskod
och en källa som styrker rättelsen. Dela inte personuppgifter, hemligheter
eller material som inte får publiceras. Ärenden och annat innehåll i ett offentligt
repository kan läsas av alla.

## Utveckla och testa

Utgå från en egen gren och kör kommandona från repositoryts rot. Projektet
använder Python 3.12. Installera beroendena i en aktiverad Python-miljö:

```sh
python -m pip install -r scripts/requirements.txt
```

Validera katalogen och kör testerna:

```sh
python -m scripts.validate --report reports/catalog-review.json
python -m unittest discover -s tests -v
```

Granska valideringsrapporten, särskilt poster som behöver kontrolleras mot
källan. För att bygga och förhandsgranska webbplatsen:

```sh
python -m scripts.build_site
python -m http.server 8000 --bind 127.0.0.1 --directory _site
```

Öppna `http://127.0.0.1:8000/` i webbläsaren. Se [README](README.md) för
mer information om webbplatsen och publicering. Import och granskning finns i
[hvkurs-import](https://github.com/aviborg/hvkurs-import).
Validering och tester kräver inte ursprungliga PDF-filer eller API-nycklar.

## Skicka en pull request

1. Håll ändringen avgränsad och lägg till eller uppdatera tester vid behov.
2. Kör relevanta kontroller och granska ändringarna innan du skickar dem.
3. Beskriv vad som ändrats, varför och hur det har testats. Länka till
   eventuella relaterade ärenden.

Kontrollera att inga API-nycklar, personuppgifter eller andra uppgifter som
inte får publiceras följer med. Även data som inte visas på webbplatsen är
synliga i ett offentligt repository om de checkas in.
