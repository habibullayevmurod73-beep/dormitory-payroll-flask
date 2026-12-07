# -*- coding: utf-8 -*-
"""Eski Excel fayllaridan ma'lumotlarni bazaga bir martalik ko'chirish.

Ishlatish:  python import_excel.py            (baza bo'sh bo'lsa)
            python import_excel.py --force    (eski bazani zaxiraga olib, qaytadan)
"""
import difflib
import glob
import os
import re
import shutil
import sys
from collections import Counter
from datetime import date, datetime, timedelta

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app import DB_PATH, DORM_CAT, connect, norm_name  # noqa: E402

DESKTOP = os.path.join(os.path.expanduser("~"), "Desktop")
DORM_FILE = os.path.join(DESKTOP, "Yotoqxona 2.xlsx")
DORM_SHEET = "Sentyabr  2026 "
KASSA_FILE = os.path.join(DESKTOP, "ётокхона  НРакага (4).xlsx")
KASSA_SHEET = "ёток (4)"
AVANS_GLOB = os.path.join(DESKTOP, "avans", "Sentyabr", "avans_*.xlsx")
MONTH = "2026-09"
NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

DEPTS = ["Karobka", "Karobka 2", "Qog'oz 1 smena", "Qog'oz 2 smena", "Qog'oz yangi", "Qog'oz",
         "Salfetka", "Streych", "AUP", "PVP", "Oshxona", "Usta", "Xitoyliklar", "Boshqa"]


def dorm_dept(s, name):
    s = (s or "").lower().replace("ʻ", "'")
    if "xitoy" in (name or "").lower():
        return "Xitoyliklar"
    rules = [("karobka sex 2", "Karobka 2"), ("karobka", "Karobka"), ("yangi qog", "Qog'oz yangi"),
             ("qog'oz", "Qog'oz"), ("streych", "Streych"), ("aup", "AUP"), ("pvp", "PVP"),
             ("salfetka", "Salfetka"), ("oshxona", "Oshxona"), ("usta", "Usta")]
    for k, v in rules:
        if k in s:
            return v
    return "Boshqa"


def avans_dept(title):
    t = (title or "").lower().replace("ʻ", "'")
    if "yangi" in t:
        return "Qog'oz yangi"
    if "2 smena" in t:
        return "Qog'oz 2 smena"
    if "1 smena" in t:
        return "Qog'oz 1 smena"
    if "karobka" in t:
        return "Karobka"
    if "salfetka" in t:
        return "Salfetka"
    return None


def match_key(name):
    s = norm_name(name).lower()
    s = re.sub(r"\b(o'g'li|ogli|o'gli|qizi)\b", " ", s).replace("h", "x")
    s = re.sub(r"[^a-z' ]", " ", s)
    return " ".join(s.split()[:2])


def main():
    force = "--force" in sys.argv
    if os.path.exists(DB_PATH):
        con = connect()
        has = con.execute("SELECT COUNT(*) FROM workers").fetchone()[0]
        con.close()
        if has and not force:
            print("Bazada ma'lumot bor. Qaytadan import uchun: python import_excel.py --force")
            return
        if has:
            bak = DB_PATH.replace(".db", f"_oldin_{datetime.now():%Y%m%d_%H%M%S}.db")
            shutil.copy2(DB_PATH, bak)
            print("Eski baza zaxiraga olindi:", bak)
    # foydalanuvchilarni saqlab qolamiz, qolganini tozalaymiz
    con = connect()
    for t in ("departments", "workers", "rooms", "residents", "avans", "dorm_payments", "kassa", "audit"):
        con.execute(f"DELETE FROM {t}")
    dept_ids = {}
    for i, d in enumerate(DEPTS):
        dept_ids[d] = con.execute("INSERT INTO departments(name,sort) VALUES(?,?)", (d, i)).lastrowid

    # ---------------- 1. Avans fayllari: ishchilar + sentyabr avanslari
    workers = {}   # id -> {"name","dept"}
    avans_rows = []
    for f in sorted(glob.glob(AVANS_GLOB)):
        if os.path.basename(f).startswith("~$"):
            continue
        wb = openpyxl.load_workbook(f, data_only=True)
        for sh in wb.sheetnames:
            if "Jami" not in sh:
                continue
            dept = avans_dept(sh)
            for r in wb[sh].iter_rows(values_only=True):
                r = list(r) + [None] * 8
                if isinstance(r[0], str) and avans_dept(r[0]):
                    dept = avans_dept(r[0])
                    continue
                name = r[1]
                if not isinstance(name, str) or name.strip() in ("Ishchi",) or "JAMI" in name.upper():
                    continue
                avans_rows.append({"name": norm_name(name), "dept": dept, "avans": r[2] or 0,
                                   "dorm": r[3] or 0, "author": r[5] or "Import",
                                   "date": r[6].date().isoformat() if isinstance(r[6], datetime) else "2026-09-17"})
    by_key = {}
    for a in avans_rows:
        k = norm_name(a["name"]).lower()
        if k not in by_key:
            wid = con.execute("INSERT INTO workers(name,department_id,created_at) VALUES(?,?,?)",
                              (a["name"], dept_ids[a["dept"]], NOW)).lastrowid
            by_key[k] = wid
            workers[wid] = {"name": a["name"], "key": match_key(a["name"])}
        a["wid"] = by_key[k]

    # ---------------- 2. Yotoqxona: xonalar va yashovchilar
    ws = openpyxl.load_workbook(DORM_FILE, data_only=True)[DORM_SHEET]
    blocks = [("2-etaj Lyuks", 0, 1, 2, 3, 1_000_000), ("1-etaj Lyuks", 4, 5, 6, 7, 1_000_000),
              ("2-etaj Oddiy", 8, 9, 10, 12, 500_000)]
    rows = list(ws.iter_rows(min_row=4, values_only=True))
    residents = []
    rooms = {}
    for sort, (sec, cn, cname, cp, cd, default_price) in enumerate(blocks, 1):
        room, last_bed = None, 0
        for r in rows:
            r = list(r) + [None] * 14
            name = r[cname]
            if isinstance(name, str) and re.search(r"\d+\s*-\s*xona", name, re.I):
                room, last_bed = int(re.search(r"(\d+)", name).group(1)), 0
                continue
            if not isinstance(name, str) or not name.strip() or not isinstance(r[cn], (int, float)):
                continue
            bed = int(r[cn])
            if bed <= last_bed:      # sarlavhasiz yangi xona (masalan 1-etaj 4-xona)
                room += 1
            last_bed = bed
            info = rooms.setdefault((sec, room), {"cap": 0, "prices": [], "sort": sort, "default": default_price})
            info["cap"] = max(info["cap"], bed)
            if name.strip().lower() in ("bo'sh", "bo`sh", "bosh"):
                continue
            price = int(r[cp]) if isinstance(r[cp], (int, float)) else None
            if price:
                info["prices"].append(price)
            residents.append({"name": norm_name(name), "sec": sec, "room": room, "price": price,
                              "dept": dorm_dept(r[cd], name)})
    room_ids = {}
    for (sec, num), info in sorted(rooms.items(), key=lambda x: (x[1]["sort"], x[0][1])):
        price = Counter(info["prices"]).most_common(1)[0][0] if info["prices"] else info["default"]
        room_ids[(sec, num)] = con.execute("INSERT INTO rooms(section,number,capacity,price,sort) VALUES(?,?,?,?,?)",
                                           (sec, num, info["cap"], price, info["sort"])).lastrowid

    # ismlarni moslashtirish: avval aniq, keyin o'xshash
    used = set()
    for res in residents:
        for wid, w in workers.items():
            if wid not in used and w["key"] == match_key(res["name"]):
                res["wid"] = wid
                used.add(wid)
                break
    report = []
    for res in residents:
        if "wid" in res:
            continue
        cands = {w["key"]: wid for wid, w in workers.items() if wid not in used}
        m = difflib.get_close_matches(match_key(res["name"]), list(cands), 1, 0.85)
        if m:
            res["wid"] = cands[m[0]]
            used.add(res["wid"])
            report.append(f"  «{res['name']}»  =  «{workers[res['wid']]['name']}»")
    for res in residents:
        if "wid" in res:
            w = workers[res["wid"]]
            if len(res["name"]) > len(w["name"]):   # to'liqroq ismni qoldiramiz
                con.execute("UPDATE workers SET name=? WHERE id=?", (res["name"], res["wid"]))
        else:
            res["wid"] = con.execute("INSERT INTO workers(name,department_id,created_at) VALUES(?,?,?)",
                                     (res["name"], dept_ids[res["dept"]], NOW)).lastrowid
        note = None if res["price"] is not None else "Excelda narx yozilmagan"
        con.execute("INSERT INTO residents(worker_id,room_id,price,start_month,note,created_at) VALUES(?,?,?,?,?,?)",
                    (res["wid"], room_ids[(res["sec"], res["room"])], res["price"] or 0, MONTH, note, NOW))

    # avans va yotoqxona ushlanmalari
    for a in avans_rows:
        aid = None
        if a["avans"]:
            aid = con.execute("INSERT INTO avans(worker_id,month,amount,date,author,note,created_at) VALUES(?,?,?,?,?,?,?)",
                              (a["wid"], MONTH, int(a["avans"]), a["date"], a["author"], "Excel'dan", NOW)).lastrowid
        if a["dorm"]:
            con.execute("INSERT INTO dorm_payments(worker_id,month,amount,method,avans_id,avans_month,date,author,note,created_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (a["wid"], MONTH, int(a["dorm"]), "avans", aid, MONTH, a["date"], a["author"], "Excel'dan", NOW))

    # ---------------- 3. Kassa
    RU = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6, "июл": 7, "авг": 8,
          "сен": 9, "окт": 10, "ноя": 11, "дек": 12}
    cats = [("Ish haqi", r"иш ҳақ|иш хақ|иш хак|иш ҳақи|oylik|oyligi|ish haq|премия|zarifa|зарифа"),
            ("Elektr", r"электр|elektr|ток"),
            ("Qarz qaytarish", r"қарз|возврат|qaytarib"),
            ("Remont", r"ремонт|remont|уста|usta|kachela|кондиционер|konditsioner|винт|santexnika|ariston|аристон|kabel|bel tesha"),
            ("Tozalash", r"тозала|чистка|tozala|бумага|bumaga|gel|дорила|bo'z"),
            ("Jihozlar", r"шкаф|shkaf|кроват|krovat|курпа|ko'rpa|ko'pacha|гилам|gilam|парда|плафон|пилесос|дазмол|dazmol|idish|диван|абой|kurpa|gul")]

    def category(note):
        n = (note or "").lower().replace("ʻ", "'")
        for c, rx in cats:
            if re.search(rx, n):
                return c
        return "Boshqa"

    ws = openpyxl.load_workbook(KASSA_FILE, data_only=True)[KASSA_SHEET]
    cur = date(2025, 8, 1)
    bal = 0
    n_k = 0
    last_ost = None
    for r in ws.iter_rows(min_row=5, values_only=True):
        r = list(r) + [None] * 10
        kirim = (r[1] or 0) + (r[2] or 0) if all(isinstance(x, (int, float)) or x is None for x in r[1:3]) else 0
        chiqim = (r[3] or 0) + (r[4] or 0) if all(isinstance(x, (int, float)) or x is None for x in r[3:5]) else 0
        if not kirim and not chiqim:
            continue
        d = None
        v = r[0]
        if isinstance(v, datetime):
            d = v.date()
            if d < cur - timedelta(days=120):
                d = d.replace(year=d.year + 1)
        elif isinstance(v, str):
            mt = re.match(r"\s*(\d{1,2})\.\s*(\d{1,2}|[а-яА-Я]{3})", v)
            if mt:
                dd = int(mt.group(1))
                mm = int(mt.group(2)) if mt.group(2).isdigit() else RU.get(mt.group(2).lower()[:3])
                if mm:
                    d = date(cur.year, mm, min(dd, 28 if mm == 2 else 30 if mm in (4, 6, 9, 11) else 31))
                    if d < cur - timedelta(days=120):
                        d = d.replace(year=d.year + 1)
        d = d or cur
        cur = d
        note = (r[8] or "").strip() if isinstance(r[8], str) else ""
        for kind, amt in (("kirim", kirim), ("chiqim", chiqim)):
            if not amt:
                continue
            if kind == "kirim":
                cat = DORM_CAT if re.search(r"йиғил|олинган|yig'ilgan|yigilgan|йиғиб", note.lower().replace("ʻ", "'")) else "Qo'shimcha kirim"
            else:
                cat = category(note)
            con.execute("INSERT INTO kassa(date,kind,amount,category,note,author,source,created_at) VALUES(?,?,?,?,?,?,?,?)",
                        (d.isoformat(), kind, int(amt), cat, note or "(Excelda izoh yozilmagan)", "Excel",
                         "import", NOW))
            bal += amt if kind == "kirim" else -amt
            n_k += 1
        if isinstance(r[5], (int, float)):
            last_ost = r[5]
    con.execute("INSERT INTO audit(author,action,details,at) VALUES(?,?,?,?)",
                ("Tizim", "Excel'dan import", f"{len(residents)} yashovchi, {len(avans_rows)} avans, {n_k} kassa yozuvi", NOW))
    con.commit()

    print("=" * 60)
    print(f"Xonalar: {len(room_ids)}   Yashovchilar: {len(residents)}")
    print(f"Ishchilar: {con.execute('SELECT COUNT(*) FROM workers').fetchone()[0]}   Avans yozuvlari: {len(avans_rows)}")
    print(f"Kassa yozuvlari: {n_k}   Hisoblangan qoldiq: {bal:,.0f}   Exceldagi qoldiq: {last_ost:,.0f}")
    if report:
        print("O'xshash ismlar bitta odam deb olindi:")
        print("\n".join(report))
    for (sec, num), info in rooms.items():
        print(f"  {sec} {num}-xona: {info['cap']} o'rin, narxlar {sorted(set(info['prices']))}")
    con.close()


if __name__ == "__main__":
    main()
