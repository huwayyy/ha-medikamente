"""Konstanten der Medikamente-Integration."""

DOMAIN = "medikamente"
PANEL_URL = "medikamente"
STATIC_URL = "/medikamente_static"

STORAGE_KEY = DOMAIN
STORAGE_VERSION = 1

# Wird für freigegebene Pläne bei jeder Statusänderung einer Einnahme gefeuert.
EVENT_DOSE = "medikamente_dose"

# Objektarten
PATIENTS = "patients"
MEDICATIONS = "medications"
PLANS = "plans"

# Status einer Einnahme
UPCOMING = "upcoming"
PENDING = "pending"
TAKEN = "taken"
SKIPPED = "skipped"
MISSED = "missed"

# Aktionen
SNOOZE = "snooze"
RESET = "reset"

# Patienten-IDs von Home-Assistant-Personen: "person:<id>"
PERSON_PREFIX = "person:"

# So weit werden nach einem Ausfall von Home Assistant Einnahmen nachgeholt.
LOOKBACK_DAYS = 2
HISTORY_DAYS = 400
FORECAST_DAYS = 365
