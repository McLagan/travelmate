"""
Italy: ESTIMATED motorway tolls (no official free price matrix exists) - km x rate of the concessionaire, class A,
VAT and ANAS share included, rounded to 0.10 EUR per ticket; a few roads charge a flat fee. Engine: tolls_km.
Known simplifications: plain rate for operators that also have mountain sections (ASPI mountain is ~18% dearer),
link roads and free stretches around toll plazas are not counted, open-system barriers are priced by km.
"""
from typing import List, Tuple

from app.services.tolls_km import KmTolls

# (operator regex, kind, class A EUR/km incl. VAT - or flat EUR, source, verified)
RATES: List[Tuple[str, str, float, str, bool]] = [
    (r"autostrade per l.? ?italia", "km", 0.07869, "autostrade.it 2026, plain (mountain 0.09315)", True),
    (r"satap", "km", 0.1400, "satapweb.it 2026: Torino-Novara Est 0.13794, Novara Est-Milano 0.14155", True),
    (r"brennero", "km", 0.0700, "autobrennero.it 2026: plain 0.06412, mountain 0.07592 (average)", True),
    (r"brebemi", "km", 0.23169, "brebemi.it (A35)", True),
    (r"raccordo autostradale valle|\brav\b", "km", 0.29354, "ravspa.it (mountain)", True),
    (r"ivrea torino piacenza|\bitp\b", "km", 0.083753, "itpspa.it A5/A55 plain 2026", True),
    (r"\bcav\b|concessioni autostradali venete", "km", 0.06577, "cavspa.it via calcolo.tools (A4 Padova-Mestre)", False),
    (r"salerno pompei napoli", "flat", 2.30, "salernopompeinapolispa.it flat class A", True),
    # official "tariffe unitarie per l'utenza 2026" pages of the operators (class A, VAT and ANAS share included)
    (r"autovia padana", "km", 0.07968, "autoviapadana.it 2026, A21 Piacenza-Brescia", True),
    (r"autostrade valdostane", "km", 0.216, "sav-a5.it 2026, mountain", True),
    (r"asti.?cuneo", "km", 0.13540, "asticuneo.it 2026, mountain", True),
    (r"pedemontana", "km", 0.1811, "Pedemontana class 1 0.14845 excl. VAT incl. ANAS (2025, Telepass moveo) +VAT", True),
    (r"sitaf|traforo autostradale del frejus", "km", 0.18,
     "sitaf.it 2026 A32 open barriers Avigliana 5.50 + Salbertrand 7.50 EUR for about 72 km Torino-Bardonecchia", True),
    # derived: SALT publishes 0.10735 excl. VAT (2025, mountain, A15); +1.5% for 2026, +22% VAT
    (r"ligure toscana|\bsalt\b", "km", 0.1329, "salt.it 0.10735 excl. VAT 2025 (A15 mountain) +1.5% 2026 +VAT", False),
    # rough: average unit tariff of the concession from ART documents (excl. VAT) + 22% VAT
    (r"alto adriatico", "km", 0.0874, "ART parere 44/2025: average 0.07166 excl. VAT (2026) +VAT", False),
    (r"serravalle", "km", 0.1033, "ART parere 11/2026: average 0.0847 excl. VAT (2026) +VAT", False),
    (r"tangenziale esterna", "km", 0.203, "about 6.70 EUR for 33 km (facile.it), not official", False),
    (r"tangenziale di napoli", "flat", 1.10, "about 1.00-1.15 EUR per passage (facile.it), not official", False),
]

IT = KmTolls(
    cc="IT", name="Italian", bbox=(35.4, 6.5, 47.2, 18.6), rates=RATES, default_rate=0.085,
    source_page="https://www.autostrade.it/en/servizi-al-cliente/pedaggio/come-si-calcola-il-pedaggio",
    note="Estimate: km on tolled motorways (OpenStreetMap) x 2026 class A rate of each operator; "
         "mountain sections and open-system barriers can differ.",
    min_km_total=4000, must_have="autostrade per", round_step=0.1, rate_source="it_rate")
