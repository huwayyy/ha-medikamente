# Medikamente für Home Assistant

Integration für Medikamentenpläne, Erinnerungen mit aktiver Bestätigung und
Lagerhaltung, mit eigener Oberfläche in der Seitenleiste.

> Diese Integration ist eine Gedächtnisstütze und kein Medizinprodukt. Verlass
> dich bei wichtigen Medikamenten nicht allein auf sie: Strom, WLAN oder Push-Dienst
> können ausfallen.

## Funktionen

- **Medikamente und Bestand:** Wirkstärke, Einheit, Packungsgröße, Haltbarkeit. Jede
  bestätigte Einnahme wird abgebucht. Warnung nach Menge oder Reichweite in Tagen.
  Ein Medikament kann einer Person oder einem Tier gehören und wird dann nur in deren
  Plänen angeboten.
- **Pläne** für Personen aus Home Assistant, manuell angelegte Personen und Tiere, mit
  beliebig vielen Medikamenten: täglich, an Wochentagen, alle X Tage, im Zyklus mit
  Pause, bei Bedarf oder mit Abstand nach einem anderen Medikament. Jede Uhrzeit hat ihre
  eigene Dosis.
- **Erinnerungen** mit „Genommen“, „Später“ und „Auslassen“ direkt in der Nachricht. Sie
  wiederholen sich, bis jemand reagiert. Wegwischen gilt nicht als Bestätigung.
- **Verlauf** mit Uhrzeit und Name der bestätigenden Person. Alles lässt sich rückgängig machen.
- **Private Pläne, Medikamente und Personen,** die nur ihr Ersteller sieht.

## Installation

Benötigt Home Assistant 2026.2 oder neuer.

1. HACS → ⋮ → *Benutzerdefinierte Repositories* → `https://github.com/huwayyy/ha-medikamente`,
   Kategorie *Integration*, dann installieren. Alternativ den Ordner
   `custom_components/medikamente` nach `config/custom_components/` kopieren.
2. Home Assistant neu starten.
3. *Einstellungen → Geräte & Dienste → Integration hinzufügen → Medikamente*.

Danach in der Seitenleiste unter **Medikamente** zuerst ein Medikament und dann einen Plan
anlegen. Für Erinnerungen auf dem Handy wird die Home-Assistant-App benötigt.

## Erinnerungen

Je Plan einstellbar:

| Einstellung | Vorgabe | Bedeutung |
|---|---|---|
| Wiederholen | 15 Min. | Abstand der Erinnerungen, 0 = nur einmal erinnern |
| „Später“ | 30 Min. | Pause nach „Später“ |
| „Nicht bestätigt“ | 12 Std. | Danach enden die Erinnerungen und die Einnahme wird als *nicht bestätigt* geführt. Sie lässt sich weiterhin nachtragen. 0 = erinnert unbegrenzt |
| Diskret | aus (bei privaten Plänen an) | Nennt weder Name noch Medikament in der Nachricht |

### Kategorien

Jedes Medikament im Plan kann eine Kategorie haben, z. B. „Zum Essen“. Einnahmen mit gleicher
Uhrzeit und gleicher Kategorie kommen in einer gemeinsamen Nachricht, auch aus verschiedenen
Plänen. Jede Person und jedes Tier bekommt dabei eine eigene Nachricht. „Genommen“ bestätigt dann alles, was in der Nachricht
steht; einzeln geht es in der Oberfläche. Ohne Kategorie wird je Plan zusammengefasst.

### Abstand zu einem anderen Medikament

Mit „Nach einem anderen“ wird z. B. eine Stunde nach einem anderen Medikament **desselben
Plans** erinnert. Die Zeit läuft ab der tatsächlichen Bestätigung, auch bei „Auslassen“.
Das geht auch nur alle X Tage und, wenn das erste Medikament mehrmals täglich genommen wird,
wahlweise nur nach einer bestimmten Uhrzeit. Wird das erste Medikament gar nicht bestätigt,
gelten nach Ablauf der Frist beide als *nicht bestätigt*.

### Empfänger

Ohne ausgewähltes Gerät erscheint die Erinnerung als Benachrichtigung in Home Assistant.
Bei privaten Plänen entfällt das, da diese Benachrichtigungen alle Nutzer sehen. Andere
Dienste als die Home-Assistant-App (z. B. Telegram) erhalten nur Text; bestätigt wird dann in
der Oberfläche.

## Bedarfsmedikamente vom Startbildschirm erfassen (Android)

Das Medikament muss in einem Plan auf „Bei Bedarf“ stehen.

Alle Vorlagen zum Kopieren stehen in der Oberfläche unter *Heute → Einnahme
erfassen → Auf den Startbildschirm legen*.

- **Widget zum Erfassen** (z. B. Insulin): Aktions-Widget mit `medikamente.ask` und dem Namen des
  Medikaments. Ein Tipp schickt eine Benachrichtigung mit Eingabefeld auf deine eigenen Handys. Die
  Antwort wird erfasst und bestätigt, mit „Rückgängig“. Ungültige Eingaben werden nicht gebucht.
- **Widget zur Anzeige:** Template-Widget mit letzter Einnahme, Anzahl von heute und Bestand. Es liest
  den Sensor „Letzte Einnahme“, den es nur für nicht private Pläne und Medikamente gibt.
- **Verknüpfung:** Öffnet direkt die Eingabe in der Oberfläche.
- **Feste Menge:** Aktions-Widget mit `medikamente.take`, z. B. `medication: Ibuprofen` und
  `amount: 1`. Jeder Tipp wird sofort und ohne Rückfrage gebucht.

## Was „privat“ bedeutet

Für andere Nutzer existieren private Einträge nicht: weder in der Oberfläche noch als
Entität, Gerät, Ereignis oder HA-Benachrichtigung. Auch die Reichweite gemeinsam genutzter
Medikamente berücksichtigt fremde private Pläne nicht.

- Ein privater Plan darf ein gemeinsames Medikament verwenden. Dessen Bestand sehen dann
  aber alle. Soll auch das verborgen bleiben, das Medikament ebenfalls als privat markieren.
- Wird ein Plan erst nachträglich privat, bleiben frühere Zustände in der
  Home-Assistant-Historie.
- **Administratoren** mit Zugriff auf Dateien, Backups oder den Ereignisbus können die Daten
  technisch einsehen. Sie liegen unverschlüsselt in `.storage/medikamente`.
- Wird ein Nutzer gelöscht, werden auch seine privaten Einträge gelöscht.

Nicht private Einträge können alle angemeldeten Nutzer sehen und bearbeiten.

## Automationen

Für nicht private Einträge gibt es:

- **Entitäten:** je Medikament Bestand, Reichweite, letzte Einnahme und „Bestand niedrig“; je Plan „Einnahme
  offen“, „Nächste Einnahme“ und ein Taster zum Bestätigen (z. B. für NFC-Tags).
- **Aktionen:** `medikamente.confirm`, `medikamente.take` (Bedarfsmedikament erfassen),
  `medikamente.ask` (Menge per Benachrichtigung abfragen) und `medikamente.adjust_stock`.
- **Ereignis** `medikamente_dose` mit `status` (`pending`, `taken`, `skipped`, `missed`),
  `plan`, `person`, `medication`, `amount`, `unit` und `due`.

```yaml
# Lampe blinkt, wenn eine Einnahme nicht bestätigt wurde
triggers:
  - trigger: event
    event_type: medikamente_dose
    event_data:
      status: missed
actions:
  - action: light.turn_on
    target:
      entity_id: light.flur
    data:
      flash: long
```

Beim Entfernen der Integration werden alle Daten gelöscht.

## Entwicklung

```sh
pip install -r requirements_test.txt
pytest
```
