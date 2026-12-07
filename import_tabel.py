# -*- coding: utf-8 -*-
"""Tabel faylidagi rasmiy ism-familiyalarni bazadagi ishchilarga moslash.

Ishlatish:  python import_tabel.py           — faqat ko'rsatadi (hech narsa o'zgarmaydi)
            python import_tabel.py --apply   — bazaga yozadi (oldin zaxira oladi)
"""
import difflib
import os
import re
import shutil
import sys
from datetime import datetime

import openpyxl

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from app import DB_PATH, connect, norm_name  # noqa: E402

TABEL_FILE = os.path.join(os.path.expanduser("~"), "Downloads", "Tabel 2025 (1).xlsx")
SHEETS = ["Sentyabr", "oktyabr"]           # Sentyabrda bo'lim sarlavhalari to'liq
NOW = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

# Tabel bo'limi -> dasturdagi bo'lim
SECTION_DEPT = [("gofra", "Karobka"), ("цех по производству", "Karobka"), ("ауп", "AUP"), ("пвп", "PVP"),
                ("1-brigada", "Qog'oz 1 smena"), ("2-brigada", "Qog'oz 2 smena"),
                ("qog'oz", "Qog'oz"), ("salfetka", "Salfetka")]
# Avans fayllaridan kelgan (o'zingiz ishlatadigan) bo'limlar o'zgartirilmaydi
KEEP_DEPTS = {"Karobka", "Qog'oz 1 smena", "Qog'oz 2 smena", "Qog'oz yangi", "Salfetka"}
QOG = {"Qog'oz", "Qog'oz 1 smena", "Qog'oz 2 smena", "Qog'oz yangi"}
FAMILY = {"Karobka": {"Karobka"}, "Salfetka": {"Salfetka"}, "Qog'oz 1 smena": QOG, "Qog'oz 2 smena": QOG,
          "Qog'oz yangi": QOG}


def same_family(worker_dept, tabel_dept):
    """Faqat ism yoki o'xshash ism bo'yicha moslashda bo'limlar mos kelishi shart."""
    fam = FAMILY.get(worker_dept)
    return fam is None or tabel_dept in fam


def section_of(text):
    t = (text or "").lower().replace("ʻ", "'").replace("`", "'")
    for k, v in SECTION_DEPT:
        if k in t:
            return v
    return None


def key(name):
    s = norm_name(name).lower().replace("ʻ", "'").replace("`", "'")
    s = re.sub(r"\b(o'g'li|ogli|o'gli|o'g'l|qizi)\b", " ", s).replace("h", "x").replace("т", "t")
    s = re.sub(r"[^a-z' ]", " ", s)
    return " ".join(s.split()[:2])


def read_tabel():
    wb = openpyxl.load_workbook(TABEL_FILE, data_only=True, read_only=True)
    out, seen = [], set()
    for sh in SHEETS:
        dept = None
        for r in wb[sh].iter_rows(values_only=True):
            r = list(r) + [None] * 6
            cells = [c for c in r[2:5] if isinstance(c, str) and c.strip()]
            sec = next((section_of(c) for c in cells if section_of(c)), None)
            if sec and not (isinstance(r[3], (int, float)) and isinstance(r[4], str) and len(r[4].split()) >= 2
                            and not section_of(r[4])):
                dept = sec
                continue
            name = r[4]
            if not isinstance(name, str) or not name.strip() or name.strip() in ("Ф.И.О.",) or not dept:
                continue
            name = norm_name(name.replace("Т", "T") if re.match(r"^Т[a-z]", name.strip()) else name)
            if key(name) in seen:
                continue
            seen.add(key(name))
            out.append({"name": name, "dept": dept, "sheet": sh})
    return out


def main():
    apply = "--apply" in sys.argv
    tabel = read_tabel()
    con = connect()
    depts = {r["name"]: r["id"] for r in con.execute("SELECT id,name FROM departments")}
    workers = [dict(r) | {"dept": next((n for n, i in depts.items() if i == r["department_id"]), None)}
               for r in con.execute("SELECT * FROM workers WHERE active=1")]

    # 1) aniq moslik (familiya + ism)
    match, used = {}, set()
    tk = {}
    for i, t in enumerate(tabel):
        tk.setdefault(key(t["name"]), []).append(i)
    for w in workers:
        c = [i for i in tk.get(key(w["name"]), []) if i not in used]
        if c:
            match[w["id"]] = (c[0], "aniq")
            used.add(c[0])
    # 2) o'xshash yozilgan (ikkala tomondan ham eng yaqini bo'lsa)
    for w in workers:
        if w["id"] in match or len(key(w["name"]).split()) < 2:
            continue
        free = {key(tabel[i]["name"]): i for i in range(len(tabel))
                if i not in used and same_family(w["dept"], tabel[i]["dept"])}
        best = difflib.get_close_matches(key(w["name"]), list(free), 1, 0.82)
        if not best:
            continue
        i = free[best[0]]
        rivals = [x for x in workers if x["id"] not in match and x["id"] != w["id"]]
        back = difflib.get_close_matches(best[0], [key(x["name"]) for x in rivals] + [key(w["name"])], 1, 0.82)
        if back and back[0] == key(w["name"]):
            match[w["id"]] = (i, "o'xshash")
            used.add(i)
    # 3) faqat ismi yozilganlar (Ziyoda, Oydin ...) — tabelda yagona nomzod bo'lsa
    for w in workers:
        if w["id"] in match or len(key(w["name"]).split()) != 1 or w["dept"] not in FAMILY:
            continue
        first = key(w["name"])
        cands = [i for i in range(len(tabel)) if i not in used and same_family(w["dept"], tabel[i]["dept"]) and any(
            tok.startswith(first) or difflib.SequenceMatcher(None, tok, first).ratio() >= 0.85
            for tok in key(tabel[i]["name"]).split()[1:2])]
        if len(cands) == 1:
            match[w["id"]] = (cands[0], "faqat ism")
            used.add(cands[0])

    renames, dept_changes = [], []
    print("=" * 70)
    for w in workers:
        if w["id"] not in match:
            continue
        i, how = match[w["id"]]
        t = tabel[i]
        new_name = t["name"]
        if how != "aniq" and len(norm_name(w["name"]).split()) > len(new_name.split()):
            new_name = w["name"]          # bazadagi ism to'liqroq bo'lsa, o'shani qoldiramiz
        new_dept = w["dept"] if w["dept"] in KEEP_DEPTS else t["dept"]
        if new_name != w["name"]:
            renames.append((w, new_name, how))
        if new_dept != w["dept"]:
            dept_changes.append((w, new_dept))
    new_workers = [tabel[i] for i in range(len(tabel)) if i not in used]
    not_in_tabel = [w for w in workers if w["id"] not in match]

    print(f"Tabelda: {len(tabel)} ishchi | bazada: {len(workers)} | mos keldi: {len(match)}")
    print(f"\nISMI TO'G'RILANADI ({len(renames)}):")
    for w, n, how in renames:
        print(f"  [{how:9}] {w['name']:38} -> {n}")
    print(f"\nBO'LIMI BELGILANADI ({len(dept_changes)}):")
    for w, d in dept_changes:
        print(f"  {w['name']:40} {w['dept'] or '—'} -> {d}")
    print(f"\nYANGI QO'SHILADI ({len(new_workers)}):")
    for t in new_workers:
        print(f"  {t['dept']:18} {t['name']}")
    print(f"\nTABELDA YO'Q, bazada qoladi ({len(not_in_tabel)}):")
    for w in not_in_tabel:
        print(f"  {w['dept'] or '—':18} {w['name']}")

    if not apply:
        print("\n(Sinov rejimi — hech narsa o'zgarmadi. Qo'llash uchun: python import_tabel.py --apply)")
        return
    bak = DB_PATH.replace(".db", f"_tabeldan_oldin_{datetime.now():%Y%m%d_%H%M%S}.db")
    con.close()
    shutil.copy2(DB_PATH, bak)
    con = connect()

    def dept_id(name):
        if name not in depts:
            depts[name] = con.execute("INSERT INTO departments(name,sort) VALUES(?,50)", (name,)).lastrowid
        return depts[name]

    for w, n, _ in renames:
        con.execute("UPDATE workers SET name=? WHERE id=?", (n, w["id"]))
    for w, d in dept_changes:
        con.execute("UPDATE workers SET department_id=? WHERE id=?", (dept_id(d), w["id"]))
    for t in new_workers:
        con.execute("INSERT INTO workers(name,department_id,note,created_at) VALUES(?,?,?,?)",
                    (t["name"], dept_id(t["dept"]), "Tabeldan", NOW))
    con.execute("INSERT INTO audit(author,action,details,at) VALUES(?,?,?,?)",
                ("Tizim", "Tabeldan moslash", f"{len(renames)} ism, {len(dept_changes)} bo'lim, {len(new_workers)} yangi", NOW))
    con.commit()
    print("\nQo'llandi. Zaxira:", bak)


if __name__ == "__main__":
    main()
