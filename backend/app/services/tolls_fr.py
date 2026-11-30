"""
France: ESTIMATED motorway tolls - km on the tolled network (OpenStreetMap) x a per-km rate for class 1 (car up to
2 m, VAT included). The real price is per entry/exit pair and differs between operators and sections; official grids
are PDFs per operator (APRR/AREA, Vinci: ASF/Cofiroute/Escota, Sanef/SAPN...). Until those are imported, every
operator starts with the national average and the admin can set its rate. Open-system barriers are priced by km too.
"""
from typing import List, Tuple

from app.services.tolls_km import KmTolls

# ART (French transport regulator), "Synthèse des comptes des SCA - exercice 2024", Figure 3: TMKP class 1 at
# 1 Feb 2024, EUR/km excl. VAT = toll revenue / km driven on the operator's network (read from the chart, +-0.002).
# Converted: +20% VAT, +0.9% (Feb 2025) and +0.94% (Feb 2026) class 1 increases. It is an AVERAGE over all trips:
# long trips are usually a bit cheaper per km, short ones dearer.
ART = "https://www.autorite-transports.fr/wp-content/uploads/2025/12/synthese_des_comptes_sca_2024-1.pdf"
_K = 1.20 * 1.009 * 1.0094


def _r(rx: str, tmkp_ht: float, who: str) -> Tuple[str, str, float, str, bool]:
    return rx, "km", round(tmkp_ht * _K, 4), f"ART TMKP 2024 {who} {tmkp_ht} excl. VAT, +VAT +2025/26 increases", True


RATES: List[Tuple[str, str, float, str, bool]] = [
    _r(r"\basf\b|autoroutes du sud", 0.0854, "ASF"),
    _r(r"escota", 0.1005, "Escota"),
    _r(r"cofiroute", 0.0972, "Cofiroute (interurban)"),
    _r(r"arcour", 0.1809, "Arcour (A19)"),
    _r(r"arcos", 0.1675, "Arcos (A355)"),
    _r(r"a.?li[eé]nor", 0.1470, "A'liénor (A65)"),
    _r(r"\baprr\b", 0.0771, "APRR"),
    _r(r"adelac", 0.3334, "Adelac (A41 north)"),
    _r(r"ali[aé]e", 0.0369, "Aliaé (A79)"),
    _r(r"\barea\b", 0.1089, "AREA"),
    _r(r"\bsapn\b", 0.1055, "SAPN"),
    _r(r"\bsanef\b", 0.0787, "Sanef"),
    _r(r"\batmb\b", 0.1357, "ATMB"),
    _r(r"alb[eé]a", 0.1809, "Albéa (A150)"),
    _r(r"alicorne", 0.2061, "Alicorne (A88)"),
    _r(r"\balis\b", 0.1843, "Alis (A28)"),
    _r(r"atlandes", 0.0670, "Atlandes (A63)"),
    _r(r"sftrf", 0.1324, "SFTRF (A43, without the Fréjus tunnel)"),
    _r(r"vinci", 0.0905, "Vinci group average"),
    (r"viaduc de millau|\bcevm\b", "flat", 11.30, "leviaducdemillau / decree 28.01.2026: 11.30 EUR, 13.80 EUR 15.06-15.09", True),
    # Italian operators of the border stretch (Ventimiglia, Fréjus/Mont Blanc approach) mapped as France by OSM
    (r"s\.?\s?p\.?\s?a\b", "km", 0.085, "Italian operator near the border, Italian default", True),
]

FR = KmTolls(
    cc="FR", name="French", bbox=(41.3, -5.2, 51.1, 9.6), rates=RATES, default_rate=0.10,
    source_page="https://www.autoroutes.fr/fr/les-tarifs-de-peage.htm",
    note="Estimate: km on tolled motorways (OpenStreetMap) x average class 1 rate (about 0.09-0.12 EUR/km depending "
         "on the operator); the price at the booth depends on the exact entry and exit.",
    min_km_total=6000, must_have=r"aprr|vinci|asf|sanef", round_step=0.1, rate_source="fr_rate")
