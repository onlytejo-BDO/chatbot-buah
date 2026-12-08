"""
sop_engine.py
Membaca dokumen SOP dari sebuah folder, memecahnya menjadi potongan (chunk),
dan mencari potongan yang paling relevan dengan pertanyaan (TF-IDF sederhana).
Format yang didukung: .txt, .md, .pdf, .docx, .xlsx, .csv
File yang namanya diawali "_" diabaikan (dipakai untuk catatan/panduan).
"""

import math
import re
from datetime import date, datetime
from collections import Counter
from pathlib import Path

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    import docx
except ImportError:
    docx = None

EKSTENSI = {".txt", ".md", ".pdf", ".docx", ".xlsx", ".csv"}

STOP = set("""
yang dan di ke dari untuk dengan atau pada adalah ini itu apa bagaimana cara
saya kami kita mau ingin bisa dapat akan sudah belum tidak jika kalau bila oleh
dalam sebagai juga ada apakah berapa kenapa mengapa kapan dimana siapa agar para
sebuah tersebut harus perlu tolong mohon bapak ibu kak min admin
""".split())


# Sinonim / bahasa sehari-hari -> kata baku yang dipakai di SOP.
# Tambahkan sendiri di sini kalau ada istilah mitra yang belum dikenali.
SINONIM = {
    "telat": "terlambat", "keterlambatan": "terlambat", "lambat": "terlambat",
    "terlambatnya": "terlambat", "delay": "terlambat",
    "sanksi": "denda", "penalti": "denda", "hukuman": "denda", "didenda": "denda",
    "lapor": "laporan", "melapor": "laporan", "melaporkan": "laporan",
    "pelaporan": "laporan", "dilaporkan": "laporan", "pelapor": "laporan",
    "fake": "palsu", "bohong": "palsu", "gps": "lokasi", "absen": "clock",
    "absensi": "clock", "resi": "waybill", "awb": "waybill",
    "bandingan": "banding", "naik": "banding",
    "dilarang": "terlarang", "larangan": "terlarang",
    "rusak": "rusak", "kemasan": "packaging", "bungkus": "packaging",
    "kardus": "packaging", "packing": "packaging",
    "kurir": "driver", "sopir": "driver", "supir": "driver",
    "toko": "outlet", "agen": "outlet", "mitra": "outlet",
    "diskon": "diskon", "hadiah": "reward", "bonus": "reward", "insentif": "reward",
}


def token(teks):
    kata = re.findall(r"[a-z0-9]+", teks.lower())
    hasil = []
    for k in kata:
        k = SINONIM.get(k, k)
        for akhiran in ("nya", "lah", "kah"):
            if k.endswith(akhiran) and len(k) > len(akhiran) + 3:
                k = k[: -len(akhiran)]
                break
        if k not in STOP and len(k) > 1:
            hasil.append(k)
    return hasil


# ------------------------------------------------------------------
# MEMBACA FILE
# ------------------------------------------------------------------


def _nilai_sel(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _tabel_ke_teks(judul, baris):
    """Baris pertama dianggap header. Tiap baris data jadi satu kalimat
    'Header: nilai | Header: nilai' agar tetap bermakna saat dipotong."""
    baris = [[_nilai_sel(c) for c in r] for r in baris]
    baris = [r for r in baris if any(r)]
    if len(baris) < 2:
        return ""
    header = baris[0]
    isi = [f"## {judul}"]
    for r in baris[1:]:
        pasang = [
            f"{(header[i] if i < len(header) and header[i] else f'kolom{i + 1}')}: {v}"
            for i, v in enumerate(r) if v
        ]
        if pasang:
            isi.append(" | ".join(pasang))
    return "\n".join(isi)


BULAN_ID = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
            "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]


def _format_sel(sel):
    """Ubah isi sel Excel menjadi teks seperti yang tampil di Excel."""
    v = sel.value
    if v is None:
        return ""
    fmt = (sel.number_format or "").lower()

    if isinstance(v, (datetime, date)):
        if "mmm" in fmt and "d" not in fmt.replace("mmm", ""):
            return f"{BULAN_ID[v.month - 1]}-{str(v.year)[2:]}"
        if isinstance(v, datetime) and (v.hour or v.minute):
            return v.strftime("%d-%m-%Y %H:%M")
        return v.strftime("%d-%m-%Y")

    if isinstance(v, bool):
        return "Ya" if v else "Tidak"

    if isinstance(v, (int, float)):
        if "%" in fmt:
            m = re.search(r"0\.(0+)%", fmt)
            desimal = len(m.group(1)) if m else 0
            return f"{v * 100:.{desimal}f}%"
        if isinstance(v, float):
            if v.is_integer():
                return str(int(v))
            return str(round(v, 6))
        return str(v)

    return str(v).strip()


def _sheet_ke_teks(ws):
    """Mendukung baris judul di atas tabel, header dua baris, dan sel gabungan."""
    grid = [[_format_sel(c) for c in row] for row in ws.iter_rows()]
    if not grid:
        return ""
    lebar = max(len(r) for r in grid)
    grid = [r + [""] * (lebar - len(r)) for r in grid]

    # baris header = baris pertama yang terisi minimal 3 kolom
    h = next((i for i, r in enumerate(grid) if sum(1 for x in r if x) >= 3), None)
    if h is None:
        return ""

    keterangan = [" ".join(x for x in r if x) for r in grid[:h] if any(r)]

    atas = list(grid[h])
    dua_baris = False
    for m in ws.merged_cells.ranges:
        if m.min_row == h + 1 and m.max_row == h + 1 and m.max_col > m.min_col:
            label = grid[h][m.min_col - 1]
            for c in range(m.min_col, m.max_col + 1):
                atas[c - 1] = label
        if m.min_row == h + 1 and m.max_row == h + 2 and m.max_col == m.min_col:
            dua_baris = True

    bawah = grid[h + 1] if dua_baris and h + 1 < len(grid) else [""] * lebar
    nama = []
    for j in range(lebar):
        a, b = atas[j], bawah[j]
        if a and b and a != b:
            nama.append(f"{a} {b}")
        else:
            nama.append(a or b or f"kolom{j + 1}")

    judul = ws.title + "".join(f" | {k}" for k in keterangan)
    isi = [f"## {judul}"]
    for r in grid[h + (2 if dua_baris else 1):]:
        pasang = [f"{nama[j]}: {v}" for j, v in enumerate(r) if v]
        if pasang:
            isi.append(" | ".join(pasang))
    return "\n".join(isi) if len(isi) > 1 else ""


def _baca_excel(path):
    try:
        import openpyxl
    except ImportError:
        raise RuntimeError("library 'openpyxl' belum terpasang")
    wb = openpyxl.load_workbook(str(path), data_only=True)
    bagian = []
    for ws in wb.worksheets:
        if ws.sheet_state != "visible":
            continue
        teks = _sheet_ke_teks(ws)
        if teks:
            bagian.append(teks)
    return "\n\n".join(bagian)


def _baca_csv(path):
    import csv
    mentah = path.read_text(encoding="utf-8-sig", errors="ignore")
    try:
        dialek = csv.Sniffer().sniff(mentah[:2000], delimiters=",;\t")
    except Exception:
        dialek = csv.excel
    baris = list(csv.reader(mentah.splitlines(), dialek))
    return _tabel_ke_teks(path.stem, baris)


def baca_file(path):
    ext = path.suffix.lower()

    if ext in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="ignore")

    if ext == ".pdf":
        if PdfReader is None:
            raise RuntimeError("library 'pypdf' belum terpasang")
        pembaca = PdfReader(str(path))
        return "\n\n".join((h.extract_text() or "") for h in pembaca.pages)

    if ext == ".docx":
        if docx is None:
            raise RuntimeError("library 'python-docx' belum terpasang")
        dok = docx.Document(str(path))
        bagian = [p.text for p in dok.paragraphs if p.text.strip()]
        for tabel in dok.tables:
            for baris in tabel.rows:
                sel = [s.text.strip() for s in baris.cells if s.text.strip()]
                if sel:
                    bagian.append(" | ".join(sel))
        return "\n\n".join(bagian)

    if ext == ".xlsx":
        return _baca_excel(path)

    if ext == ".csv":
        return _baca_csv(path)

    return ""


def daftar_file(folder):
    folder = Path(folder)
    if not folder.exists():
        return []
    return sorted(
        p for p in folder.rglob("*")
        if p.is_file() and p.suffix.lower() in EKSTENSI and not p.name.startswith("_")
    )


# ------------------------------------------------------------------
# MEMECAH MENJADI CHUNK
# ------------------------------------------------------------------

def _potong(teks, maks):
    bagian = []
    for baris in teks.split("\n"):
        if len(baris) <= maks:
            bagian.append(baris)
        else:
            bagian.extend(s for s in re.split(r"(?<=[.!?])\s+", baris) if s)

    hasil, buf = [], ""
    for b in bagian:
        if buf and len(buf) + len(b) + 1 > maks:
            hasil.append(buf)
            buf = ""
        buf += ("\n" if buf else "") + b
    if buf:
        hasil.append(buf)
    return hasil


def pecah_chunk(teks, sumber, maks=900):
    # Pastikan setiap baris judul (# / ## / ###) berdiri sendiri, walau penulis
    # lupa memberi baris kosong di atas atau di bawahnya.
    teks = re.sub(r"^[ \t]*(#{1,6}[ \t]+.*)$", r"\n\1\n", teks, flags=re.M)
    paragraf = [p.strip() for p in re.split(r"\n\s*\n", teks) if p.strip()]
    chunks = []
    judul = ""
    buf = ""

    def simpan():
        nonlocal buf
        if buf.strip():
            chunks.append({"sumber": sumber, "judul": judul, "teks": buf.strip()})
        buf = ""

    for p in paragraf:
        baris = p.split("\n")
        if baris[0].lstrip().startswith("#"):
            simpan()
            judul = baris[0].lstrip("# ").strip()
            p = "\n".join(baris[1:]).strip()
            if not p:
                continue

        potongan = _potong(p, maks) if len(p) > maks else [p]
        for bagian in potongan:
            if buf and len(buf) + len(bagian) + 2 > maks:
                simpan()
            buf += bagian + "\n\n"

    simpan()
    return chunks


# ------------------------------------------------------------------
# INDEKS & PENCARIAN (TF-IDF)
# ------------------------------------------------------------------

def bangun_indeks(chunks):
    df = Counter()
    for c in chunks:
        c["tf"] = Counter(token(c["judul"] + " " + c["teks"]))
        for t in c["tf"]:
            df[t] += 1

    n = len(chunks)
    idf = {t: math.log((n + 1) / (d + 0.5)) + 1 for t, d in df.items()}

    for c in chunks:
        vek = {t: (1 + math.log(f)) * idf[t] for t, f in c["tf"].items()}
        c["vek"] = vek
        c["norma"] = math.sqrt(sum(v * v for v in vek.values())) or 1.0
    return idf


def cari_chunk(query, chunks, idf, k=5):
    """Mengembalikan daftar (skor, chunk) terurut dari yang paling relevan."""
    q = Counter(token(query))
    qv = {t: (1 + math.log(f)) * idf[t] for t, f in q.items() if t in idf}
    if not qv:
        return []
    qn = math.sqrt(sum(v * v for v in qv.values())) or 1.0

    hasil = []
    for c in chunks:
        skor = sum(v * c["vek"].get(t, 0.0) for t, v in qv.items()) / (qn * c["norma"])
        if skor > 0:
            hasil.append((skor, c))
    hasil.sort(key=lambda x: x[0], reverse=True)
    return hasil[:k]


def muat_folder(folder):
    """Membaca semua SOP. Mengembalikan (chunks, idf, nama_dokumen, gagal)."""
    chunks, nama, gagal = [], [], []
    for path in daftar_file(folder):
        try:
            teks = baca_file(path)
        except Exception as e:
            gagal.append(f"{path.name} ({e})")
            continue
        potongan = pecah_chunk(teks, path.name)
        jenis = "tabel" if path.suffix.lower() in (".xlsx", ".csv") else "teks"
        for c in potongan:
            c["jenis"] = jenis
        if potongan:
            chunks.extend(potongan)
            nama.append(path.name)
        else:
            gagal.append(f"{path.name} (kosong atau tidak terbaca)")
    idf = bangun_indeks(chunks) if chunks else {}
    return chunks, idf, nama, gagal
