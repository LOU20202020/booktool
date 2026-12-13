"""回归自测：每次改完代码都必须跑一遍。

用法：python tests/regression.py
print("
=== 内置转换引擎：查找顺序 ===")
import tempfile as _tf
from core import convert as _C

_real_root = _C.bundle_root
_tmp = _tf.mkdtemp()
os.makedirs(os.path.join(_tmp, "Calibre"), exist_ok=True)
with open(os.path.join(_tmp, "Calibre", "ebook-convert.exe"), "w") as _fh:
    _fh.write("")
_C.bundle_root = lambda: _tmp                      # 假装程序装在这个目录
check(_C.bundled_binary().endswith("ebook-convert.exe"), "exe 旁边有 Calibre 就先用它",
      _C.bundled_binary())
check(_C.is_bundled(), "认得出这是自带的那份")
check("内置" in _C.engine_label(), "界面上写「内置 Calibre」", _C.engine_label())
check(_C.sub_env().get("CALIBRE_CONFIG_DIRECTORY", "").startswith(_tmp),
      "配置目录跟着程序走（换台机器也带得走）",
      _C.sub_env().get("CALIBRE_CONFIG_DIRECTORY", "")[:60])
os.remove(os.path.join(_tmp, "Calibre", "ebook-convert.exe"))
check(_C.bundled_binary() == "", "没有自带的那份就退回探本机安装")
_C.bundle_root = _real_root

全部通过退出码 0，失败退出码 1。
"""
from __future__ import annotations

import math
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pymupdf as fitz
from PIL import Image

from core import cover as cover_core
from core import pdfops

TMP = tempfile.mkdtemp(prefix="booktool_test_")
from _check import Checker

_C = Checker()
check = _C.check
FAILS = _C.failures


def make_pdf(name: str, pages: int, w=419.53, h=595.28, label=True) -> str:
    path = os.path.join(TMP, name)
    doc = fitz.open()
    for i in range(pages):
        p = doc.new_page(width=w, height=h)
        if label:
            p.insert_text((60, 120), str(i + 1), fontname="helv", fontsize=90)
    doc.save(path)
    doc.close()
    return path


def texts(path: str, page: int) -> str:
    with fitz.open(path) as d:
        return d[page].get_text().replace("\n", " ")


def nums(path: str, page: int) -> list[int]:
    out = []
    for tok in texts(path, page).split():
        if tok.isdigit():
            out.append(int(tok))
    return out


def main() -> int:
    # ---------------- 小册子 A5 ----------------
    src16 = make_pdf("s16.pdf", 16)
    out = os.path.join(TMP, "b5.pdf")
    st = pdfops.impose_booklet(src16, out, max_sheets=5)
    with fitz.open(out) as d:
        w, h = d[0].rect.width, d[0].rect.height
        n = len(d)
    check("小册子A5 面数=8", n == 8, f"got {n}")
    check("小册子A5 是 A4 横向", abs(w - 841.89) < 1 and abs(h - 595.28) < 1, f"{w:.1f}x{h:.1f}")
    check("小册子A5 第1张正面 = 16|1", set(nums(out, 0)) == {16, 1}, str(nums(out, 0)))
    check("小册子A5 第1张背面 = 2|15", set(nums(out, 1)) == {2, 15}, str(nums(out, 1)))

    # ---------------- 小册子 A6 ----------------
    out6 = os.path.join(TMP, "b6.pdf")
    pdfops.impose_booklet(src16, out6, max_sheets=5, book_size="A6")
    with fitz.open(out6) as d:
        n6 = len(d)
    check("A6 面数=4（张数减半）", n6 == 4, f"got {n6}")
    check("A6 正面 = 16,1 | 12,5（上半第 1 张、下半第 3 张）",
          set(nums(out6, 0)) == {16, 1, 12, 5}, str(nums(out6, 0)))
    check("A6 背面 = 2,15 | 6,11",
          set(nums(out6, 1)) == {2, 15, 6, 11}, str(nums(out6, 1)))
    check("A6 第 2 张纸 = 14,3 | 10,7（上半第 2 张、下半第 4 张）",
          set(nums(out6, 2)) == {14, 3, 10, 7}, str(nums(out6, 2)))
    check("A6 后半叠装订面 = 4,13 | 8,9",
          set(nums(out6, 3)) == {4, 13, 8, 9}, str(nums(out6, 3)))
    # 整叠对半分：4 张纸 → 上半 1、2 张，下半 3、4 张。切一刀后上半叠放下半叠
    # 就恢复成印刷顺序，一张不用挑；旧实现是相邻两张配一张，切开后得逐张归位
    check("A6 按整叠对半分配对",
          set(nums(out6, 0)) == {16, 1} | {12, 5} and set(nums(out6, 2)) == {14, 3} | {10, 7},
          "上下两半的纸序不对")

    # ---------------- A6 裁切线 ----------------
    def cut_segments(path: str, page: int = 0) -> list:
        """横中线上那几条线：只看 y 落在纸高的 1/2 附近、水平走向的路径。"""
        with fitz.open(path) as d:
            mid = d[page].rect.height / 2
            return [dr["rect"] for dr in d[page].get_drawings()
                    if abs(dr["rect"].y0 - mid) < 0.8 and abs(dr["rect"].y1 - mid) < 0.8]

    segs = cut_segments(out6)
    check("A6 裁切线 = 2 条（左右纸边各一条）", len(segs) == 2, f"got {len(segs)}")
    longest = max((r.width for r in segs), default=0.0)
    check("A6 裁切线长 8mm", abs(longest - 8 * pdfops.MM) < 0.4, f"{longest:.1f}pt")
    check("A6 裁切线不穿画面（两条都在纸边）",
          longest < pdfops.A4_W / 4
          and all(r.x0 < 1 or r.x1 > pdfops.A4_W - 1 for r in segs),
          str([f"{r.x0:.0f}-{r.x1:.0f}" for r in segs]))
    check("A6 背面也画裁切线", len(cut_segments(out6, 1)) == 2, "背面一条都没有")

    out6n = os.path.join(TMP, "b6_nomark.pdf")
    pdfops.impose_booklet(src16, out6n, max_sheets=5, book_size="A6", cut_marks=False)
    check("关掉裁切线就一根线都没有", len(cut_segments(out6n)) == 0, str(cut_segments(out6n)))

    out6l = os.path.join(TMP, "b6_long.pdf")
    pdfops.impose_booklet(src16, out6l, max_sheets=5, book_size="A6", cut_mark_mm=15)
    long_seg = max((r.width for r in cut_segments(out6l)), default=0.0)
    check("裁切线长度可调（15mm）", abs(long_seg - 15 * pdfops.MM) < 0.4, f"{long_seg:.1f}pt")
    check("A5 小册子不长裁切线", len(cut_segments(out)) == 0, str(cut_segments(out)))

    # ---------------- 打孔标记（书脊折缝）----------------
    def dots(path: str, page: int = 0, dot_mm: float = 0.8) -> list:
        """折缝上的实心小点：外框接近正方形、边长 ≈ 点径。"""
        side = dot_mm * pdfops.MM
        with fitz.open(path) as d:
            return [dr["rect"] for dr in d[page].get_drawings()
                    if abs(dr["rect"].width - side) < 0.4 and abs(dr["rect"].height - side) < 0.4]

    def centers(rects) -> list:
        return sorted(r.y0 + r.height / 2 for r in rects)

    def try_booklet(srcp, outp, **kw) -> str:
        """跑一次拼版，返回错误串（空串 = 成功）。"""
        try:
            pdfops.impose_booklet(srcp, outp, **kw)
            return ""
        except Exception as e:                      # noqa: BLE001
            return f"{type(e).__name__}: {e}"

    pk = dict(count=5, edge_mm=15, dot_mm=0.8)
    outpk = os.path.join(TMP, "b_punch.pdf")
    stp = pdfops.impose_booklet(src16, outpk, max_sheets=5, punch=pk)
    dp = dots(outpk)
    check("A5 打孔 = 5 个点", len(dp) == 5, f"got {len(dp)}")
    check("打孔统计跟着走（4 张纸 × 5）", stp["punch_dots"] == 20, str(stp["punch_dots"]))
    with fitz.open(outpk) as d:
        W, H = d[0].rect.width, d[0].rect.height
    check("点都在折缝上", all(abs(r.x0 + r.width / 2 - W / 2) < 0.6 for r in dp),
          str([round(r.x0 + r.width / 2, 1) for r in dp]))
    ys = centers(dp)
    check("首末孔离上下切口 15mm",
          abs(ys[0] - 15 * pdfops.MM) < 0.5 and abs(ys[-1] - (H - 15 * pdfops.MM)) < 0.5,
          f"{ys[0]:.1f} / {ys[-1]:.1f}")
    gaps = [b - a for a, b in zip(ys, ys[1:])]
    check("中间孔等分", max(gaps) - min(gaps) < 0.5, str([round(g, 1) for g in gaps]))
    check("默认只画外面那面（背面 0 个点）", len(dots(outpk, 1)) == 0, str(len(dots(outpk, 1))))
    check("不勾打孔就一个点都没有", len(dots(out)) == 0, f"got {len(dots(out))}")

    outpk6 = os.path.join(TMP, "b_punch_a6.pdf")
    pdfops.impose_booklet(src16, outpk6, max_sheets=5, book_size="A6",
                          punch=dict(pk, both_sides=True))
    d6 = dots(outpk6)
    check("A6 一张纸上下各一组孔 = 10 个点", len(d6) == 10, f"got {len(d6)}")
    with fitz.open(outpk6) as d:
        H6 = d[0].rect.height
    up = [y for y in centers(d6) if y < H6 / 2]
    check("A6 上半本的 5 个点上下对称",
          len(up) == 5 and abs((up[0] - 15 * pdfops.MM)
                               - (H6 / 2 - 15 * pdfops.MM - up[-1])) < 0.5,
          str([round(v, 1) for v in up]))
    check("A6 选了双面就两面都有点", len(dots(outpk6, 1)) == 10, str(len(dots(outpk6, 1))))

    # ---------------- 前后各加 2 页空白 ----------------
    src12 = make_pdf("s12.pdf", 12)
    outpd = os.path.join(TMP, "b_pad.pdf")
    stpd = pdfops.impose_booklet(src12, outpd, max_sheets=5, pad_blank=2)
    check("补白：12 页 + 前后各 2 = 16 面 → 4 张纸", stpd["sheets"] == 4, str(stpd["sheets"]))
    check("补白统计回传", stpd["pad_blank"] == 2, str(stpd["pad_blank"]))
    nums_pd = set()
    for i in range(8):
        nums_pd |= set(nums(outpd, i))
    check("补白不影响原稿页序", nums_pd == set(range(1, 13)), str(sorted(nums_pd)))
    check("第一张纸正反面都是空白（开头两页补白）",
          nums(outpd, 0) == [] and nums(outpd, 1) == [], f"{nums(outpd, 0)} / {nums(outpd, 1)}")
    blank_cells = sum(2 - len(nums(outpd, i)) for i in range(8))
    check("补白：16 面里正好 4 格空白（前后各 2）", blank_cells == 4, str(blank_cells))

    stpd2 = pdfops.impose_booklet(src12, os.path.join(TMP, "b_pad_skip.pdf"), max_sheets=5,
                                  skip=2, pad_blank=2)
    got2 = set()
    for i in range(8):
        got2 |= set(nums(os.path.join(TMP, "b_pad_skip.pdf"), i))
    check("起始页 + 补白：从第 3 页起，页序 3..12", got2 == set(range(3, 13)), str(sorted(got2)))
    check("起始页 + 补白：10 页 + 4 补白 → 补到 16 面",
          stpd2["sheets"] == 4, str(stpd2["sheets"]))

    err = try_booklet(src12, os.path.join(TMP, "b_pad_a6.pdf"), book_size="A6", pad_blank=2)
    check("A6 也能带补白页", not err, err)
    check("不勾补白就不变", pdfops.impose_booklet(
        src12, os.path.join(TMP, "b_nopad.pdf"), max_sheets=5)["sheets"] == 3, "12 页应 3 张")

    # ---------------- A6 帖内张数必须成双 ----------------
    # 一张 A4 装两页 A6，帖内张数单数就有一页配不上、切开是半张废纸
    odd = []
    for tot in range(8, 401, 4):
        if math.ceil(tot / 4) % 2:      # 总张数单数的情况由"末尾补 4 页"兜住，见下一条
            continue
        for cap in (2, 4, 6, 8):
            for c in pdfops.split_signatures_a6(tot, cap):
                if math.ceil(c / 4) % 2:
                    odd.append((tot, cap, c))
    check("A6 每帖张数都是偶数（总张数成双时）", not odd, str(odd[:3]))
    check("A6 分帖页数不多不少",
          sum(pdfops.split_signatures_a6(199, 4)) == 199, str(pdfops.split_signatures_a6(199, 4)))
    st_odd = pdfops.impose_booklet(src12, os.path.join(TMP, "b_a6odd.pdf"),
                                   max_sheets=5, book_size="A6")
    check("A6 单数张的稿子会补到成双（12 面 3 张 → 16 面 4 张 → 2 张 A4）",
          st_odd["sheets"] == 2 and st_odd["pages"] == 4,
          f"{st_odd['sheets']} 张 / {st_odd['pages']} 页")

    # ---------------- A6 整本一帖（不分帖）----------------
    # 勾上就是整本对半分：16 面 = 4 张纸，上半 1、2 张 / 下半 3、4 张
    out_one = os.path.join(TMP, "b_one.pdf")
    st_one = pdfops.impose_booklet(src16, out_one, max_sheets=2, book_size="A6", one_sig=True)
    check("不分帖：整本只有 1 帖", st_one["signatures"] == 1, str(st_one["signatures"]))
    check("不分帖：16 面 → 2 张 A4（4 张纸对半分）", st_one["sheets"] == 2, str(st_one["sheets"]))
    check("不分帖：整本对半分 = 16,1 | 12,5",
          set(nums(out_one, 0)) == {16, 1, 12, 5}, str(nums(out_one, 0)))
    # 同样 16 面、不勾不分帖、每册 8 面 → 2 帖；配对仍按整叠对半分（跨帖），
    # 所以第一张纸的上半是帖1 第 1 张、下半是帖2 第 1 张
    st_two = pdfops.impose_booklet(src16, os.path.join(TMP, "b_two.pdf"),
                                   max_sheets=2, book_size="A6")
    check("分帖：16 面分 2 帖", st_two["signatures"] == 2, str(st_two["signatures"]))
    check("分帖也按整叠对半分：第一张纸 = 8,1 | 16,9",
          set(nums(os.path.join(TMP, "b_two.pdf"), 0)) == {8, 1, 16, 9},
          str(nums(os.path.join(TMP, "b_two.pdf"), 0)))

    # ---------------- 整页空白（没有内容流）----------------
    # 真书稿里章前页、凑印张的空白页就是这种：show_pdf_page 抛
    # "nothing to show - source page empty"，一个空白页就能让整本拼不出来
    srcbl = os.path.join(TMP, "s_blank.pdf")
    db = fitz.open()
    for i in range(8):
        pg = db.new_page(width=419.53, height=595.28)
        if i != 3:                         # 第 4 页一个字都不写 = 真空白页
            pg.insert_text((60, 120), str(i + 1), fontname="helv", fontsize=90)
    db.save(srcbl)
    db.close()
    with fitz.open(srcbl) as d:
        check("样张第 4 页确实没有内容流", d[3].get_contents() == [], "样张不是真空白页")

    err = try_booklet(srcbl, os.path.join(TMP, "b_blank.pdf"), max_sheets=5)
    check("空白页不让小册子拼版失败（A5）", not err, err)
    with fitz.open(os.path.join(TMP, "b_blank.pdf")) as d:
        check("空白页没影响张数", len(d) == 4, f"got {len(d)}")
        check("空白页没把别的页顶替掉",
              set(nums(os.path.join(TMP, "b_blank.pdf"), 0)) == {8, 1}
              and set(nums(os.path.join(TMP, "b_blank.pdf"), 1)) == {2, 7},
              str(nums(os.path.join(TMP, "b_blank.pdf"), 0)))
    err = try_booklet(srcbl, os.path.join(TMP, "b_blank_a6.pdf"), book_size="A6")
    check("空白页不让 A6 拼版失败", not err, err)

    srcall = os.path.join(TMP, "s_allblank.pdf")
    da = fitz.open()
    for _ in range(4):
        da.new_page(width=419.53, height=595.28)
    da.save(srcall)
    da.close()
    allblank = os.path.join(TMP, "b_allblank.pdf")
    err = try_booklet(srcall, allblank, book_size="A6")
    check("整本全空白也不炸（A6）", not err, err)
    with fitz.open(allblank) as d:
        check("全空白 A6 仍是 2 张纸", len(d) == 2, f"got {len(d)}")

    # ---------------- 补空白 ----------------
    src14 = make_pdf("s14.pdf", 14)
    out14 = os.path.join(TMP, "b14.pdf")
    st14 = pdfops.impose_booklet(src14, out14, max_sheets=5)
    check("14 页补到 16 面（2 格空白）", st14["blanks"] == 2, str(st14))
    check("14 页最外张只有 1/2（另半是空白）",
          set(nums(out14, 0)) == {1} and set(nums(out14, 1)) == {2},
          f"{nums(out14, 0)} / {nums(out14, 1)}")

    # ---------------- 四堆叠 ----------------
    outfs = os.path.join(TMP, "fs.pdf")
    pdfops.impose_fourstack(src16, outfs)
    check("四堆叠 第1面 = 1,5,9,13", set(nums(outfs, 0)) == {1, 5, 9, 13}, str(nums(outfs, 0)))
    check("四堆叠 第2面 = 2,6,10,14", set(nums(outfs, 1)) == {2, 6, 10, 14}, str(nums(outfs, 1)))

    # ---------------- 4合1 ----------------
    out4 = os.path.join(TMP, "4up.pdf")
    pdfops.impose_fourup(src16, out4, layout="A", start_page=3)
    check("4合1 模式A 起始3 = 3,4,5,6", set(nums(out4, 0)) == {3, 4, 5, 6}, str(nums(out4, 0)))
    out4c = os.path.join(TMP, "4upc.pdf")
    pdfops.impose_fourup(src16, out4c, layout="C")
    check("4合1 模式C = 3,1,4,2", set(nums(out4c, 0)) == {1, 2, 3, 4}, str(nums(out4c, 0)))

    # ---------------- 分拆 ----------------
    src206 = make_pdf("s206.pdf", 206)
    import ui  # noqa: F401  仅确认包可导入
    parts = [(0, 68), (69, 137), (138, 205)]
    counts = []
    for k, (a, b) in enumerate(parts):
        p = os.path.join(TMP, f"part{k}.pdf")
        d = fitz.open(src206)
        o = fitz.open()
        o.insert_pdf(d, from_page=a, to_page=b)
        o.save(p)
        counts.append(len(o))
        o.close(); d.close()
    check("分拆 3 份 = 69/69/68", counts == [69, 69, 68], str(counts))

    # ---------------- 合并 ----------------
    merged = os.path.join(TMP, "merged.pdf")
    stm = pdfops.merge_pdfs([src16, src206], merged)
    check("合并页数 = 222", stm["pages"] == 222, str(stm))
    check("合并第 17 页是第二个文件第 1 页", 1 in nums(merged, 16), str(nums(merged, 16)))

    # ---------------- 加页码 ----------------
    outn = os.path.join(TMP, "num.pdf")
    pdfops.add_page_numbers(src16, outn, start=1, fmt="{n}", pos="bottom-center",
                                  font_size=10, margin_mm=12, skip=1)
    check("加页码 跳过封面：首页无页码", nums(outn, 0) == [1] or nums(outn, 0) == [])
    check("加页码 第2页显示 1", 1 in nums(outn, 1), str(nums(outn, 1)))
    check("加页码 最后一页显示 15", 15 in nums(outn, 15), str(nums(outn, 15)))

    # ---------------- 封面 ----------------
    img = cover_core.render_cover(148, 210, 12, 3, dpi=120, title="认出 Java",
                                  subtitle="从一行代码开始", author="LOU0122 著", spine_pt=16)
    mm_w, mm_h = img.width / 120 * 25.4, img.height / 120 * 25.4
    check("封面展开尺寸 ≈ 314×216mm", abs(mm_w - 314) < 1.5 and abs(mm_h - 216) < 1.5,
          f"{mm_w:.1f}x{mm_h:.1f}")
    corners = [img.getpixel((1, 1)), img.getpixel((img.width - 2, 1)),
               img.getpixel((1, img.height - 2)), img.getpixel((img.width - 2, img.height - 2))]
    check("封面四角不是白（出血有内容）", all(c != (255, 255, 255) for c in corners), str(corners))

    cov_pdf = os.path.join(TMP, "cover.pdf")
    cover_core.save_pdf(img, cov_pdf, dpi=120)
    with fitz.open(cov_pdf) as d:
        pw, ph = d[0].rect.width / 72 * 25.4, d[0].rect.height / 72 * 25.4
    check("封面 PDF 页面尺寸正确", abs(pw - 314) < 1.5 and abs(ph - 216) < 1.5, f"{pw:.1f}x{ph:.1f}")

    # ---------------- 异常/特殊稿件 ----------------
    mixed = os.path.join(TMP, "mixed.pdf")
    d = fitz.open()
    for i in range(8):
        sz = (595, 842) if i % 2 == 0 else (420, 595)
        pg = d.new_page(width=sz[0], height=sz[1])
        pg.insert_text((40, 80), str(i + 1), fontsize=40)
    d.save(mixed); d.close()
    om = os.path.join(TMP, "o_mixed.pdf")
    stm = pdfops.impose_booklet(mixed, om)
    check("A4/A5 混排能拼", stm["sheets"] == 2 and abs(fitz.open(om)[0].rect.width - 842) < 2,
          f"{stm['sheets']} 张")

    scan = os.path.join(TMP, "scan.pdf")
    d = fitz.open()
    for i in range(8):
        pg = d.new_page(width=595, height=842)
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 60, 80)); pix.clear_with(200)
        pg.insert_image(pg.rect, pixmap=pix)
    d.save(scan); d.close()
    os_ = os.path.join(TMP, "o_scan.pdf")
    sts = pdfops.impose_booklet(scan, os_)
    check("扫描件（无文字层）能拼", sts["sheets"] == 2, f"{sts['sheets']} 张")

    enc = os.path.join(TMP, "enc.pdf")
    d = fitz.open(); d.new_page(); d.save(enc, encryption=fitz.PDF_ENCRYPT_AES_256,
                                          owner_pw="o", user_pw="u"); d.close()
    try:
        pdfops.impose_booklet(enc, os.path.join(TMP, "o_enc.pdf"))
        check("加密 PDF 给出明确提示", False, "没有报错")
    except Exception as e:  # noqa: BLE001
        msg = pdfops.friendly_error(e, enc)
        check("加密 PDF 给出明确提示", "密码" in msg, msg)

    # ---------------- 不覆盖同名文件 ----------------
    dup = os.path.join(TMP, "dup.pdf")
    open(dup, "wb").write(b"x")
    alt = pdfops.unique_path(dup)
    check("同名输出自动改名", alt != dup and alt.endswith("-2.pdf"), alt)
    open(alt, "wb").write(b"x")
    check("再加一个变 -3", pdfops.unique_path(dup).endswith("-3.pdf"), pdfops.unique_path(dup))

    # ---------------- 大稿加页码不许慢 ----------------
    import time as _t
    big = os.path.join(TMP, "big300.pdf")
    with fitz.open() as d:
        for i in range(300):
            d.new_page(width=595, height=842).insert_text((60, 100), f"P{i}", fontsize=20)
        d.save(big)
    t0 = _t.time()
    pdfops.add_page_numbers(big, os.path.join(TMP, "big300_num.pdf"))
    dt = _t.time() - t0
    # 这条盯的是"别退回慢实现"（PyMuPDF 版 0.1s 级，老的 pypdf 版 10s 级），
    # 但绝对秒数也吃机器：慢机器 / 换了 Python 小版本都会误报。
    # 默认仍卡 6s；需要时用 BOOKTOOL_PERF_BUDGET=15 覆盖，
    # 别为了让这条变绿去改实现。
    budget = float(os.environ.get("BOOKTOOL_PERF_BUDGET", "6.0"))
    check(f"300 页加页码 {dt:.2f}s（<{budget:g}s）", dt < budget)

    # ---------------- 辅助线不许进成品 ----------------
    from PIL import ImageChops

    def _cov(marks, sheet):
        return cover_core.render_cover(148, 210, 10.4, 3, dpi=72, title="测试书名",
                                       author="作者", template="classic",
                                       crop_marks=marks, sheet=sheet)

    for sheet in ("cover", "a4"):
        da = ImageChops.difference(_cov(True, sheet), _cov(False, sheet)).convert("L")
        W, H = da.size
        mm = 72 / 25.4
        if sheet == "a4":
            sc = min(1.0, (297 - 10) / (148 * 2 + 10.4 + 6), (210 - 10) / (210 + 6))
            w = int((148 * 2 + 10.4 + 6) * mm * sc)
            h = int((210 + 6) * mm * sc)
            px, py = (W - w) // 2, (H - h) // 2
            b = int(3 * mm * sc)
            box = (px + b, py + b, px + w - b, py + h - b)
        else:
            b = int(3 * mm)
            box = (b, b, W - b, H - b)
        inner = da.crop(box)
        bad = sum(1 for v in inner.getdata() if v > 8)
        check(f"辅助线不进成品（{sheet}）", bad == 0, f"{bad} 个像素")

    # ---------------- 封面模板 ----------------
    check("书脊按页数算（204 页 80g）",
          abs(cover_core.spine_from_pages(204, "80g 胶版") - 10.6) < 0.15,
          str(cover_core.spine_from_pages(204, "80g 胶版")))
    for tpl in cover_core.TEMPLATES:
        img = cover_core.render_cover(148, 210, 10.6, dpi=72, title="测试书名",
                                      subtitle="副标题", author="作者",
                                      template=tpl, palette="米白·朱红",
                                      back_text="封底文字", barcode=True)
        w_mm = (148 * 2 + 10.6 + 6) * 72 / 25.4
        check(f"封面模板 {tpl} 能渲染", abs(img.width - w_mm) < 4 and img.height > 500,
              f"{img.size}")

    # ---------------- 页边距：填多少，纸上离边多少（不能再靠"看着还行"） ----------------
    MMv = 72 / 25.4

    def _solid(name, wmm, hmm, pages=8):
        path = os.path.join(TMP, name)
        doc = fitz.open()
        for _ in range(pages):
            pg = doc.new_page(width=wmm * MMv, height=hmm * MMv)
            pg.draw_rect(pg.rect, color=None, fill=(0.2, 0.35, 0.6))
        doc.save(path)
        doc.close()
        return path

    _solid("margin_a5.pdf", 148, 210)
    a6 = _solid("margin_a6.pdf", 105, 148)
    def _ink_mm(pdf, page_no=0, dpi=72):
        doc = fitz.open(pdf)
        pix = doc[page_no].get_pixmap(dpi=dpi)
        doc.close()
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        w, h = img.size
        px = img.load()
        xs, ys = [], []
        for y in range(h):
            for x in range(w):
                r, g, b = px[x, y]
                if not (r > 240 and g > 240 and b > 240):
                    xs.append(x)
                    ys.append(y)
        k = dpi / 25.4
        return min(xs) / k, min(ys) / k, max(xs) / k, max(ys) / k

    # 4合1：填 0 不许有隐藏白边（旧版写死 3pt），填 10 左右必须真的 10
    st = pdfops.impose_fourup(a6, os.path.join(TMP, "reg_4up0.pdf"), "A", 0, 1)
    x0, y0, x1, y1 = _ink_mm(os.path.join(TMP, "reg_4up0.pdf"))
    check("4合1 边距 0 时贴边（误差<1mm）", max(x0, y0, 210 - x1, 297 - y1) < 1.0,
          f"{x0:.1f}/{y0:.1f}/{210 - x1:.1f}/{297 - y1:.1f}")
    st = pdfops.impose_fourup(a6, os.path.join(TMP, "reg_4up10.pdf"), "A", 10, 1)
    x0, y0, x1, y1 = _ink_mm(os.path.join(TMP, "reg_4up10.pdf"))
    m = st["margins_mm"]
    check("4合1 边距 10mm：左右真的 10（±0.6）", abs(x0 - 10) < 0.6 and abs((210 - x1) - 10) < 0.6,
          f"左{x0:.1f} 右{210 - x1:.1f}")
    check("4合1 报的实际边距和纸上一致（±0.6）",
          abs(m["left"] - x0) < 0.6 and abs(m["top"] - y0) < 0.6,
          f"报{m['top']:.1f}/{m['left']:.1f} 实{y0:.1f}/{x0:.1f}")

    # 跨页大图拼版：中线处不许有缝（粉丝反馈的那条规则）
    def _white_mm_at(pdf, x_mm, y_mm, dpi=100):
        """在中线附近量最长的连续白边，跨过中线就算有缝。"""
        doc = fitz.open(pdf)
        pix = doc[0].get_pixmap(dpi=dpi)
        doc.close()
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        w, h = img.size
        px = img.load()
        k = dpi / 25.4
        cx, cy = int(x_mm * k), int(y_mm * k)

        def white(x, y):
            return px[x, y][0] > 240 and px[x, y][1] > 240 and px[x, y][2] > 240

        # 沿中线上下各扫 10mm，看是否被白边穿过
        best = 0
        y = max(0, cy - int(10 * k))
        while y < min(h, cy + int(10 * k)):
            length = 0
            while y < min(h, cy + int(10 * k)) and white(cx, y):
                length += 1
                y += 1
            best = max(best, length)
            y += 1
        vert = best / k

        best = 0
        x = max(0, cx - int(10 * k))
        while x < min(w, cx + int(10 * k)):
            length = 0
            while x < min(w, cx + int(10 * k)) and white(x, cy):
                length += 1
                x += 1
            best = max(best, length)
            x += 1
        return vert, best / k

    spread = os.path.join(TMP, "spread.pdf")
    sd = fitz.open()
    for _ in range(8):
        sp = sd.new_page(width=297 * MMv, height=210 * MMv)
        sp.draw_rect(sp.rect, color=None, fill=(0.25, 0.4, 0.6))
    sd.save(spread)
    sd.close()

    out_sp = os.path.join(TMP, "spread_4up.pdf")
    pdfops.impose_fourup(spread, out_sp, "A", 0, 1)
    v_gap, h_gap = _white_mm_at(out_sp, 105, 148.5)
    check("4合1 跨页稿：竖直中线不留缝（<1mm）", v_gap < 1.0, f"{v_gap:.1f}mm")
    check("4合1 跨页稿：水平中线不留缝（<1mm）", h_gap < 1.0, f"{h_gap:.1f}mm")

    out_bk = os.path.join(TMP, "spread_bk.pdf")
    pdfops.impose_booklet(spread, out_bk, 2, "left", False, "contain", 0, 0, 1, "A5")
    v_gap, h_gap = _white_mm_at(out_bk, 148.5, 105, dpi=100)   # 对折线在纸中间
    check("小册子 跨页稿：对折线不留缝（<1mm）", h_gap < 1.0, f"{h_gap:.1f}mm")

    # ---------------- 结果 ----------------
    return _C.finish("✅ 全部通过")


if __name__ == "__main__":
    sys.exit(main())
