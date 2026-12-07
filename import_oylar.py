# -*- coding: utf-8 -*-
"""Yotoqxona 2.xlsx dagi Iyul/Avgust/Sentyabr varaqlarini ishchi-oy bo'yicha bazaga kiritish.

Ranglar: qora summa — to'langan, qizil — to'lanmagan, xitoyliklar — ozod, bo'sh summa — narxsiz.
Kassadagi «Iyul/Avgust oyida yig'ilgan pullar» umumiy qatorlari ishchilar bo'yicha to'lovlarga
almashtiriladi (jami summa bir xil bo'lsagina).

Ishlatish:  python import_oylar.py            — faqat ko'rsatadi
            python import_oylar.py --apply    — bazaga yozadi (oldin zaxira oladi)
"""
import difflib
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app import DB_PATH, connect, norm_name  # noqa: E402

XL = os.path.join(os.path.expanduser("~"), "Desktop", "Yotoqxona 2.xlsx")
SHEETS = {"2026-07": "Iyul", "2026-08": "Avgust 2026", "2026-09": "Sentyabr  2026 "}
LUMPS = {"2026-07": 143, "2026-08": 155}          # kassadagi umumiy qatorlar (id)
SEP_DATE = "2026-09-30"
BLOCKS = [("2-etaj Lyuks", 0, 1, 2, 3), ("1-etaj Lyuks", 4, 5, 6, 7), ("2-etaj Oddiy", 8, 9, 10, 12)]
NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
NOTE = "Excel jadvalidan"
SKIP = {("2026-07", "salomov zafar")}             # o'sha oyda yotmagan — yashash yozilmaydi


def key(name):
    s = norm_name(name).lower().replace("ʻ", "'")
    s = re.sub(r"\b(o'g'li|ogli|o'gli|qizi)\b", " ", s).replace("h", "x")
    s = re.sub(r"[^a-z0-9' ]", " ", s)
    return " ".join(s.split()[:2])


def read_sheet(ws):
    rows = list(ws.iter_rows(min_row=4))
    out = []
    for sec, cn, cname, cp, cd in BLOCKS:
        room, last = None, 0
        for r in rows:
            r = list(r) + [None] * 14
            nm = r[cname].value if r[cname] is not None else None
            if isinstance(nm, str) and re.search(r"\d+\s*-\s*xona", nm, re.I):
                room, last = int(re.search(r"(\d+)", nm).group(1)), 0
                continue
            if not isinstance(nm, str) or not nm.strip() or room is None:
                continue
            if nm.strip().lower() in ("bo'sh", "bosh"):
                last += 1
                continue
            num = r[cn].value
            bed = int(num) if isinstance(num, (int, float)) else last + 1
            if bed <= last and isinstance(num, (int, float)):
                room += 1          # sarlavhasiz yangi xona (1-etaj 4-xona)
            last = bed
            pc = r[cp]
            price = int(pc.value) if isinstance(pc.value, (int, float)) else 0
            col = pc.font.color if pc.value is not None else None
            red = bool(col is not None and col.type == "rgb" and col.rgb == "FFFF0000")
            name = norm_name(nm)
            if "xitoy" in name.lower():
                status = "ozod"
            elif not price:
                status = "narxsiz"
            else:
                status = "tolanmagan" if red else "tolangan"
            out.append({"sec": sec, "room": room, "name": name, "price": price, "status": status})
    return out


def main():
    apply = "--apply" in sys.argv
    wb = openpyxl.load_workbook(XL)
    data = {m: [e for e in read_sheet(wb[s]) if (m, key(e["name"])) not in SKIP] for m, s in SHEETS.items()}
    con = connect()
    rooms = {(r["section"], r["number"]): r["id"] for r in con.execute("SELECT * FROM rooms")}
    workers = [dict(r) for r in con.execute("SELECT * FROM workers")]
    wkeys = {}
    for w in workers:
        wkeys.setdefault(key(w["name"]), w)

    report, new_workers, matched = [], {}, {}

    def find(name):
        k = key(name)
        if k in matched:
            return matched[k]
        w = wkeys.get(k)
        how = "aniq"
        if not w and len(k.split()) == 1:          # faqat ism (Bilol, Mirsaid)
            c = [x for x in workers if any(t == k for t in key(x["name"]).split())]
            w, how = (c[0], "ism") if len(c) == 1 else (None, "")
        if not w and len(k.split()) == 2:
            m = difflib.get_close_matches(k, list(wkeys), 1, 0.85)
            w, how = (wkeys[m[0]], "o'xshash") if m else (None, "")
        if w and how != "aniq":
            report.append(f"  «{name}» = «{w['name']}» ({how})")
        if not w:
            w = new_workers.setdefault(k, {"id": None, "name": name})
        matched[k] = w
        return w

    for m in data:
        for e in data[m]:
            e["w"] = find(e["name"])
            e["room_id"] = rooms[(e["sec"], e["room"])]

    print("=" * 72)
    for m, rows in data.items():
        s = {st: sum(e["price"] for e in rows if e["status"] == st) for st in ("tolangan", "tolanmagan", "ozod")}
        print(f"{m}: {len(rows)} kishi | to'langan {s['tolangan']:,} | to'lanmagan {s['tolanmagan']:,} | ozod {s['ozod']:,}")
    if report:
        print("\nIsmlar moslandi:\n" + "\n".join(report))
    if new_workers:
        print("\nYangi ishchi sifatida qo'shiladi (bazada topilmadi):", ", ".join(w["name"] for w in new_workers.values()))

    if apply:
        bak = DB_PATH.replace(".db", f"_oylar_oldin_{datetime.now():%Y%m%d_%H%M%S}.db")
        con.close()
        shutil.copy2(DB_PATH, bak)
        con = connect()
        bosh = con.execute("SELECT id FROM departments WHERE name='Boshqa'").fetchone()
        for w in new_workers.values():
            w["id"] = con.execute("INSERT INTO workers(name,department_id,note,created_at) VALUES(?,?,?,?)",
                                  (w["name"], bosh["id"] if bosh else None, "Yotoqxona jadvalidan", NOW)).lastrowid

    # ---- yashash yozuvlari (iyul, avgust)
    plan_res, plan_pay, plan_ex = [], [], []
    by_w = {}
    for m in ("2026-07", "2026-08", "2026-09"):
        for e in data[m]:
            by_w.setdefault(id(e["w"]), {"w": e["w"]})[m] = e
    for item in by_w.values():
        w = item["w"]
        sep = con.execute("SELECT * FROM residents WHERE worker_id=? AND start_month<='2026-09' AND "
                          "(end_month IS NULL OR end_month>='2026-09') ORDER BY start_month LIMIT 1",
                          (w["id"] or -1,)).fetchone() if w["id"] else None
        months = [m for m in ("2026-07", "2026-08") if m in item]
        # Sentyabr yozuvi bilan bir xil xona/narx bo'lsa — uni orqaga cho'zamiz
        segs = []
        for m in months:
            e = item[m]
            if sep and sep["start_month"] > m and all(item.get(x) and item[x]["room_id"] == sep["room_id"]
                                                     and item[x]["price"] == sep["price"]
                                                     for x in ("2026-07", "2026-08") if m <= x < sep["start_month"]):
                if not any(p[0] == "extend" and p[1] == sep["id"] for p in plan_res):
                    plan_res.append(("extend", sep["id"], m, w["name"]))
                continue
            if sep and sep["start_month"] <= m:
                continue                      # allaqachon qamrab olingan (oldin kiritilgan ishchi)
            if segs and segs[-1]["room_id"] == e["room_id"] and segs[-1]["price"] == e["price"] and segs[-1]["end"] == "2026-07":
                segs[-1]["end"] = m
            else:
                segs.append({"room_id": e["room_id"], "price": e["price"], "start": m, "end": m})
        for sg in segs:
            plan_res.append(("new", w, sg, w["name"]))
        # to'lovlar va ozodlik
        for m in ("2026-07", "2026-08", "2026-09"):
            e = item.get(m)
            if not e:
                continue
            if e["status"] == "ozod":
                ex = con.execute("SELECT 1 FROM exemptions WHERE worker_id=? AND start_month<=? AND "
                                 "(end_month IS NULL OR end_month>=?)", (w["id"] or -1, m, m)).fetchone() if w["id"] else None
                if not ex:
                    plan_ex.append((w, m))
            if e["status"] == "tolangan":
                have = con.execute("SELECT COALESCE(SUM(amount),0) FROM dorm_payments WHERE deleted=0 AND worker_id=? "
                                   "AND month=?", (w["id"] or -1, m)).fetchone()[0] if w["id"] else 0
                if have < e["price"]:
                    plan_pay.append((w, m, e["price"] - have))

    lump_ok = {}
    for m, kid in LUMPS.items():
        row = con.execute("SELECT * FROM kassa WHERE id=?", (kid,)).fetchone()
        paid_after = sum(e["price"] for e in data[m] if e["status"] == "tolangan")
        lump_ok[m] = bool(row and not row["deleted"] and row["amount"] == paid_after)
        print(f"\nKassa {m}: umumiy qator {row['amount'] if row else None:,} «{row['note'] if row else ''}» | "
              f"ishchilar bo'yicha jami {paid_after:,} -> {'almashtiriladi' if lump_ok[m] else 'TENG EMAS, tegilmaydi'}")

    print(f"\nYASHASH: {sum(1 for p in plan_res if p[0] == 'extend')} ta yozuv orqaga cho'ziladi, "
          f"{sum(1 for p in plan_res if p[0] == 'new')} ta yangi yozuv")
    for p in plan_res:
        if p[0] == "new":
            sg = p[2]
            rm = con.execute("SELECT section, number FROM rooms WHERE id=?", (sg["room_id"],)).fetchone()
            print(f"  + {p[3]:38} {rm[0]} {rm[1]}-xona {sg['price']:>9,}  {sg['start']}..{sg['end']}")
    print(f"\nTO'LOVLAR qo'shiladi: {len(plan_pay)} ta, jami {sum(a for *_, a in plan_pay):,}")
    for w, m, a in plan_pay:
        if m == "2026-09":
            print(f"  + {m} {w['name']}: {a:,}")
    print(f"OZOD qilinadi: {[(w['name'], m) for w, m in plan_ex]}")
    unpaid = [(m, e["name"], e["price"]) for m in ("2026-07", "2026-08") for e in data[m] if e["status"] == "tolanmagan"]
    print(f"QARZ bo'lib chiqadiganlar (qizil): {unpaid}")

    if not apply:
        print("\n(Sinov rejimi — hech narsa o'zgarmadi.)")
        return

    for p in plan_res:
        if p[0] == "extend":
            con.execute("UPDATE residents SET start_month=? WHERE id=?", (p[2], p[1]))
        else:
            w, sg = p[1], p[2]
            con.execute("INSERT INTO residents(worker_id,room_id,price,start_month,end_month,note,created_at) "
                        "VALUES(?,?,?,?,?,?,?)", (w["id"], sg["room_id"], sg["price"], sg["start"], sg["end"], NOTE, NOW))
    for w, m, a in plan_pay:
        d = SEP_DATE if m == "2026-09" else con.execute("SELECT date FROM kassa WHERE id=?", (LUMPS[m],)).fetchone()[0]
        con.execute("INSERT INTO dorm_payments(worker_id,month,amount,method,date,author,note,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)", (w["id"], m, a, "naqd", d, "Excel", NOTE, NOW))
    for w, m in plan_ex:
        con.execute("INSERT INTO exemptions(worker_id,start_month,end_month,reason,author,created_at) VALUES(?,?,?,?,?,?)",
                    (w["id"], m, m, "Xitoyliklar ozod (Excel jadvali)", "Excel", NOW))
    for m, ok in lump_ok.items():
        if ok:
            con.execute("UPDATE kassa SET deleted=1 WHERE id=?", (LUMPS[m],))
    con.execute("INSERT INTO audit(author,action,details,at) VALUES(?,?,?,?)",
                ("Tizim", "Iyul-Avgust-Sentyabr jadvaldan kiritildi",
                 f"{len(plan_res)} yashash, {len(plan_pay)} to'lov, {len(plan_ex)} ozod; kassadagi umumiy qatorlar "
                 f"almashtirildi: {[m for m, ok in lump_ok.items() if ok]}", NOW))
    con.commit()
    print("\nQo'llandi. Zaxira:", bak)


if __name__ == "__main__":
    main()
