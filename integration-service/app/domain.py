"""Aturan domain layanan integrasi: SaranPerjalanan dari KondisiArea dan RencanaRute."""
from typing import Optional

RISK_ORDER = {"safe": 0, "caution": 1, "danger": 2}


def travel_advice(area: Optional[dict], route: Optional[dict]) -> dict:
    """Gabungkan risiko lokasi tujuan, risiko rute, dan cuaca menjadi satu saran untuk pendonor.

    go      = aman berangkat
    caution = boleh berangkat dengan hati-hati
    avoid   = sebaiknya tunda atau pilih kegiatan lain
    unknown = data kondisi kota belum tersedia
    """
    if not area and not route:
        return {"level": "unknown", "message": "Data kondisi jalan dan cuaca belum tersedia."}
    levels = [x for x in ((area or {}).get("risk_level"), (route or {}).get("max_risk_level")) if x in RISK_ORDER]
    worst = max(levels, key=RISK_ORDER.get) if levels else "safe"
    condition = ((area or {}).get("weather") or {}).get("condition")
    reasons = []
    if (area or {}).get("risk_level") == "danger":
        reasons.append("lokasi donor berada di wilayah Bahaya")
    if (route or {}).get("max_risk_level") == "danger":
        reasons.append("rute terbaik masih melewati wilayah Bahaya")
    if condition == "storm":
        reasons.append("ada badai di sekitar lokasi")
    if worst == "danger" or condition == "storm":
        return {"level": "avoid", "message": "Sebaiknya tunda keberangkatan: " + ", ".join(reasons) + "."}
    if worst == "caution" or condition == "heavy_rain":
        why = "hujan lebat" if condition == "heavy_rain" else "ada wilayah Waspada di sekitar lokasi atau rute"
        return {"level": "caution", "message": f"Boleh berangkat dengan hati-hati: {why}."}
    return {"level": "go", "message": "Kondisi aman untuk berangkat."}
