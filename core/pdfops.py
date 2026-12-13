"""拼版内核：全部用 PyMuPDF 实现（比 pypdf 快一个数量级）。

这里只有纯逻辑，不依赖 Qt，方便单测。
"""
from __future__ import annotations

import math
import os
from typing import Callable, Sequence

import pymupdf as fitz

A4_W, A4_H = 595.276, 841.890


def friendly_error(err: Exception, path: str = "") -> str:
    """把库的原始报错翻译成用户能看懂的一句话。"""
    msg = f"{type(err).__name__}: {err}"
    low = msg.lower()
    name = os.path.basename(path) if path else ""
    who = f"「{name}」" if name else "这个 PDF"
    if "encrypted" in low or "password" in low or "needs_pass" in low:
        return f"{who}设了打开密码。请先用别的软件去掉密码再导入。"
    if "filedataerror" in low or "failed to open" in low or "no such file" in low:
        return f"打不开{who}：文件可能已损坏，或者它并不是真正的 PDF。"
    if "zero pages" in low or "no pages" in low:
        return f"{who}里没有页面。"
    if "permission" in low or "access is denied" in low or "errno 13" in low:
        return "文件正被别的程序占用（比如阅读器还开着）。关掉它，或换个输出文件夹再试。"
    if "no space" in low or "errno 28" in low:
        return "磁盘空间不够了，清理一下再试。"
    return f"处理{who}时出错：{err}"


def unique_path(path: str) -> str:
    """目标已存在时自动加 -2/-3，绝不覆盖用户已有文件。"""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    i = 2
    while os.path.exists(f"{base}-{i}{ext}"):
        i += 1
    return f"{base}-{i}{ext}"
MM = 72 / 25.4
ProgressCb = Callable[[int, int], None] | None


# ---------------------------------------------------------------- 页面摆放
def _fit_box(r: fitz.Rect, sw: float, sh: float, h_align: str, v_align: str) -> fitz.Rect:
    """等比放进 r，并按 h_align/v_align 贴边（不再一律居中）。

    跨页大图拼版时，居中会在中缝两侧各留一半空白；贴内边能把空白全赶到外口，
    中间连续，裁切时再修外口。
    """
    s = min(r.width / sw, r.height / sh)
    w, h = sw * s, sh * s
    if h_align == "left":
        dx = 0.0
    elif h_align == "right":
        dx = r.width - w
    else:
        dx = (r.width - w) / 2
    if v_align == "top":
        dy = 0.0
    elif v_align == "bottom":
        dy = r.height - h
    else:
        dy = (r.height - h) / 2
    return fitz.Rect(r.x0 + dx, r.y0 + dy, r.x0 + dx + w, r.y0 + dy + h)


def place_page(dst: fitz.Page, src: fitz.Document, pno: int, cell: fitz.Rect,
               mode: str = "contain", margin: float = 0.0, rotate: int = 0,
               overlay: bool = True, h_align: str = "center", v_align: str = "center") -> None:
    """把 src 的第 pno 页放进 dst 的 cell 矩形里。

    mode: contain 等比适应 / cover 等比填满(裁边) / stretch 拉伸 / center 原大小居中
    rotate: 0 或 90（逆时针）
    h_align / v_align: contain 时靠哪边（left/center/right、top/center/bottom）
    """
    r = fitz.Rect(cell)
    if margin:
        r = fitz.Rect(r.x0 + margin, r.y0 + margin, r.x1 - margin, r.y1 - margin)
    if r.is_empty:
        return

    src_page = src[pno]
    sw, sh = src_page.rect.width, src_page.rect.height
    if rotate % 180 == 90:
        sw, sh = sh, sw

    # 真空白页（没有内容流）：show_pdf_page 会抛 "nothing to show - source page empty"，
    # 一本书里有几个整页空白（章前页、凑印张）就能让整本拼版失败，所以这里直接跳过 ——
    # 该格留白本来也是它该有的样子。
    if not src_page.get_contents():
        return

    if mode == "center":
        w = min(sw, r.width)
        h = min(sh, r.height)
        box = fitz.Rect(0, 0, w, h)
        box = box + (r.tl + ((r.width - w) / 2, (r.height - h) / 2))
        dst.show_pdf_page(box, src, pno, keep_proportion=True, overlay=overlay,
                          rotate=rotate)
        return

    if mode == "cover":
        scale = max(r.width / sw, r.height / sh)
        vis_w, vis_h = r.width / scale, r.height / scale
        # 源页里的可见区域（fitz 坐标，左上原点）
        cx, cy = src_page.rect.width / 2, src_page.rect.height / 2
        if rotate % 180 == 90:
            cx, cy = cy, cx
            vis_w, vis_h = vis_h, vis_w
        clip = fitz.Rect(cx - vis_w / 2, cy - vis_h / 2, cx + vis_w / 2, cy + vis_h / 2)
        try:
            dst.show_pdf_page(r, src, pno, keep_proportion=False, overlay=overlay,
                              rotate=rotate, clip=clip)
            return
        except Exception:
            mode = "contain"  # 老版本不支持 clip 时退回 contain

    keep = mode == "contain"
    if keep:
        box = _fit_box(r, sw, sh, h_align, v_align)
        dst.show_pdf_page(box, src, pno, keep_proportion=False, overlay=overlay, rotate=rotate)
        return
    dst.show_pdf_page(r, src, pno, keep_proportion=False, overlay=overlay, rotate=rotate)


# ---------------------------------------------------------------- 页码编排
def split_signatures(total_pages: int, max_sheets: int = 5) -> list[int]:
    """把总页数分成若干帖，每帖页数是 4 的倍数；不出现只有 1 张纸的末帖。

    返回每帖的页数（不含补白）。
    """
    total_pages = max(int(total_pages), 0)
    if total_pages == 0:
        return []
    total_sheets = math.ceil(total_pages / 4)
    if total_sheets <= max_sheets:
        return [total_pages]

    # 帖数取最接近的整数（不是一味向上取整），这样不会多出一个只有 4 张的尾巴
    k = max(1, int(round(total_sheets / max_sheets)))
    while k > 1 and total_sheets / k > max_sheets + 0.5:
        k += 1
    while k > 1 and total_sheets // k < 2:      # 每帖至少 2 张纸
        k -= 1
    base, rem = divmod(total_sheets, k)
    out, left = [], total_pages
    for i in range(k):
        # 少纸的帖放前面、满帖放后面（与已验收的四册书一致）
        sheets = base + (0 if i < k - rem else 1)
        take = min(sheets * 4, left)
        out.append(take)
        left -= take
    return [x for x in out if x > 0]


def booklet_sheets(pages_in_sig: int) -> list[list[int | None]]:
    """一帖的纸张顺序：每张 [正面左, 正面右, 背面左, 背面右]（书页号从 1 起，None=空白）。"""
    padded = pages_in_sig + (-pages_in_sig) % 4
    out = []
    for i in range(padded // 4):
        out.append([
            padded - 2 * i,          # 正面左 = 末页
            1 + 2 * i,               # 正面右 = 首页
            2 + 2 * i,               # 背面左
            padded - 1 - 2 * i,      # 背面右
        ])
    return out


def split_signatures_a6(total_pages: int, max_sheets: int = 5) -> list[int]:
    """A6 成书的分帖：每帖张数取偶数。

    A6 一张 A4 要装两页（上半前半叠、下半后半叠），帖内张数是单数时就有一页没有
    配对的下半，切完会白掉半张纸。所以这里按"两张一对"来分量，并保证末帖也是偶数张。
    """
    total_pages = max(int(total_pages), 0)
    if total_pages == 0:
        return []
    total_sheets = math.ceil(total_pages / 4)
    cap = max(1, int(max_sheets) // 2)              # 每帖最多几对
    pairs = math.ceil(total_sheets / 2)
    if pairs <= cap:
        out = [total_pages]
    else:
        k = max(1, int(round(pairs / cap)))
        while k > 1 and pairs / k > cap + 0.5:
            k += 1
        while k > 1 and pairs // k < 1:
            k -= 1
        base, rem = divmod(pairs, k)
        out, left = [], total_pages
        for i in range(k):
            take = min((base + (0 if i < k - rem else 1)) * 8, left)
            out.append(take)
            left -= take
        out = [x for x in out if x > 0]
    # 末帖页数可能正好落在单数张上（例如 20 面 = 5 张）：从上一帖挪 4 页过来凑成双
    while len(out) > 1 and math.ceil(out[-1] / 4) % 2 and out[-2] > 4:
        out[-1] += 4
        out[-2] -= 4
    while len(out) > 1 and math.ceil(out[-2] / 4) % 2 and out[-1] > 4:
        out[-2] += 4
        out[-1] -= 4
    return out


def booklet_plan(total_pages: int, max_sheets: int = 5, skip: int = 0,
                 start_page: int = 1, splitter=None) -> list[dict]:
    """返回 [{offset, count, sheets:[...]}, ...]，供渲染与统计共用。

    splitter：分帖函数，默认 split_signatures；A6 成书传 split_signatures_a6。
    """
    offset = skip + (start_page - 1)
    effective = total_pages - offset
    if effective <= 0:
        return []
    plan, cursor = [], offset
    for count in (splitter or split_signatures)(effective, max_sheets):
        plan.append({"offset": cursor, "count": count,
                     "sheets": booklet_sheets(count)})
        cursor += count
    return plan


def fourstack_order(total_pages: int, skip: int = 0, start_page: int = 1
                    ) -> tuple[list[int | None], int, int]:
    """四堆叠放：每张纸 8 页（正 4 背 4）。返回 (顺序, 张数, 每堆页数)。"""
    offset = skip + (start_page - 1)
    effective = total_pages - offset
    if effective <= 0:
        return [], 0, 0
    sheets = math.ceil(effective / 8)
    padded = sheets * 8
    group = padded // 4
    order: list[int | None] = []
    for n in range(1, sheets + 1):
        for g in (0, 1, 2, 3):
            pno = g * group + (2 * n - 1)
            order.append(offset + pno - 1 if pno <= effective else None)
        for g in (1, 0, 3, 2):
            pno = g * group + 2 * n
            order.append(offset + pno - 1 if pno <= effective else None)
    return order, sheets, group


# ---------------------------------------------------------------- 输出
def new_a4(landscape: bool = False) -> tuple[fitz.Document, fitz.Page]:
    doc = fitz.open()
    return doc, doc.new_page(width=A4_W, height=A4_H)


def punch_positions(seg_top: float, seg_bottom: float, count: int,
                    edge: float) -> list[float]:
    """一段折缝上各孔的 y 坐标：首末孔离切口 edge，中间等分。

    count >= 2；edge 会被夹住，保证孔不会挤到段中间去（否则首末孔比中间还近）。
    """
    count = max(2, int(count))
    h = seg_bottom - seg_top
    e = max(0.0, min(edge, h / 2 - 1.0))
    first, last = seg_top + e, seg_bottom - e
    if count == 2:
        return [first, last]
    step = (last - first) / (count - 1)
    return [first + step * i for i in range(count)]


def draw_punch_marks(page: fitz.Page, fold_x: float, segments: Sequence[tuple[float, float]],
                     count: int, edge: float, dot: float,
                     fold_line: bool = False,
                     color: tuple = (0, 0, 0)) -> int:
    """沿折缝（竖直中线）点几个小圆点标出孔心，返回点了几个点。

    为什么只点一个小点、不画 2mm 的孔圈：孔圈印出来又大又脏，还容易被当成正文；
    折缝上真正需要的只是一个"锥子尖落这儿"的锚点，点越小越不碍事 —— 打下去就没了。

    segments：每一折的 (y_top, y_bottom)。A5 小册子整张纸只折一次 → 一段；
    A6 成书一张 A4 裁成两本、各折一次 → 两段，每段各自对称排孔，
    否则上下两本的孔位会一高一低。
    fold_line：整条折缝淡虚线（压在书脊上，默认关）。
    """
    if count < 2 or dot <= 0:
        return 0
    r = dot / 2
    drawn = 0
    for top, bottom in segments:
        for y in punch_positions(top, bottom, count, edge):
            page.draw_circle(fitz.Point(fold_x, y), r, color=color, fill=color, width=0)
            drawn += 1
        if fold_line:
            page.draw_line(fitz.Point(fold_x, top), fitz.Point(fold_x, bottom),
                           color=(0.55, 0.55, 0.55), width=0.3, dashes="[1.5 2.5] 0")
    return drawn


def punch_segments(sheet_h: float, book_size: str) -> list[tuple[float, float]]:
    """一张纸上要折几次：A5 折一次（整张），A6 裁成两本各折一次。"""
    if book_size == "A6":
        return [(0.0, sheet_h / 2), (sheet_h / 2, sheet_h)]
    return [(0.0, sheet_h)]


def draw_cut_mark(page: fitz.Page, y: float, length: float,
                  width: float = 0.6, color: tuple = (0, 0, 0)) -> None:
    """在页面高度 y 处、左右纸边各画一条水平短线，给裁纸刀对位。

    为什么不画整条贯穿线：线一穿画面就压在正文上，印出来擦不掉，裁完还可能留半截在
    成品里。裁切线只需要在纸边给出一个"刀该落在哪"的锚点，所以两条短线从纸边往里长
    length，中间一个像素都不画。length <= 0 视为不画。
    """
    if length <= 0:
        return
    r = page.rect
    page.draw_line(fitz.Point(r.x0, y), fitz.Point(r.x0 + length, y),
                   color=color, width=width)
    page.draw_line(fitz.Point(r.x1 - length, y), fitz.Point(r.x1, y),
                   color=color, width=width)


def _punch_opts(punch: dict | None) -> dict:
    """把界面传进来的打孔参数补齐默认值。count < 2 视为不打孔。"""
    p = dict(punch or {})
    return {"count": int(p.get("count") or 0),
            "edge_mm": float(p.get("edge_mm", 15.0)),
            "dot_mm": float(p.get("dot_mm", 0.8)),
            "foldline": bool(p.get("foldline", False)),
            "both_sides": bool(p.get("both_sides", False))}


def _a6_from_a5(doc5: fitz.Document, sig_sheets: Sequence[int] | None = None,
                cut_marks: bool = True, cut_mark_mm: float = 8.0,
                punch: dict | None = None) -> tuple[fitz.Document, int]:
    """把 A5 小册子的每一面重排成 A4 竖版（A6 成书，一张纸出两页）。

    配对规则（关键）：**每一帖内部，前半叠放上半、后半叠放下半**。
      上半 = 第 1..M 张（M = ceil(帖张数 / 2)），下半 = 第 M+1..N 张。
    这样沿中线切一刀后，上半叠正好是 1..M 张、下半叠是 M+1..N 张，
    两叠各自已经是有序的，叠齐直接套在一起就能装订——不用交叉挑纸。
    （旧实现是相邻两张配一张 A4，切开后上半叠成了 1、3、5… 张，得逐张归位，等于没法用。）

    sig_sheets：每一帖的张数，配对只在帖内进行；不传就当成一整帖。
    cut_marks / cut_mark_mm：中线左右纸边各一条裁切线。
    punch：打孔参数，上下两半各自一组孔。

    返回 (文档, 画了几个孔)。
    """
    out = fitz.open()
    n = len(doc5)
    half_h = A4_H / 2
    po = _punch_opts(punch)
    show_punch = po["count"] >= 2
    holes = 0
    groups = list(sig_sheets) if sig_sheets else [max(1, n // 2)]
    base = 0                                   # 当前帖在 doc5 里的起始页（每张纸占 2 页）
    for sheets in groups:
        m = (sheets + 1) // 2                  # 上半叠拿 ceil，单数张时下半少一张
        for i in range(m):
            for side in (0, 1):                # 0=正面页, 1=背面页；一张纸两面连着出
                page = out.new_page(width=A4_W, height=A4_H)
                for j, off in enumerate((i, i + m)):
                    if off >= sheets:
                        continue               # 单数张：下半那格留白
                    idx = base + 2 * off + side
                    if idx >= n:
                        continue
                    cell = fitz.Rect(0, j * half_h, A4_W, (j + 1) * half_h)
                    # 走 place_page：整面全空白时 A5 那张纸自己没有内容流，
                    # 直接 show_pdf_page 同样会抛 source page empty
                    place_page(page, doc5, idx, cell, mode="contain")
                if cut_marks:
                    draw_cut_mark(page, half_h, cut_mark_mm * MM)
                # 打孔标记只画外侧那面（side=0 才是对折后露在外面的封面/封底），
                # 背面画了会被折进里面看不见，白费墨
                if show_punch and (side == 0 or po["both_sides"]):
                    holes += draw_punch_marks(page, A4_W / 2, punch_segments(A4_H, "A6"),
                                              po["count"], po["edge_mm"] * MM,
                                              po["dot_mm"] * MM, fold_line=po["foldline"])
        base += 2 * sheets
    return out, holes


def _pad_blank_pages(src: fitz.Document, offset: int, pad: int,
                     extra_tail: int = 0) -> fitz.Document:
    """把 src[offset:] 前后各补 pad 张真空白页，末尾再多补 extra_tail 张。

    为什么要单独建一份文档而不是在拼版里算偏移：补白页会影响帖数、页序、跨帖配对，
    让 plan 直接看"补过白的页数"最不容易错；代价是多一次 insert_pdf，可接受。
    """
    out = fitz.open()
    w = src[0].rect.width if len(src) else A4_W
    h = src[0].rect.height if len(src) else A4_H
    for _ in range(pad):
        out.new_page(width=w, height=h)
    if len(src) > offset:
        out.insert_pdf(src, from_page=offset, to_page=len(src) - 1)
    for _ in range(pad + max(0, int(extra_tail))):
        out.new_page(width=w, height=h)
    return out


def impose_booklet(src_path: str, out_path: str, max_sheets: int = 5,
                   binding: str = "left", mirror: bool = False,
                   mode: str = "contain", margin_mm: float = 0.0,
                   skip: int = 0, start_page: int = 1,
                   book_size: str = "A5",
                   progress: ProgressCb = None,
                   cut_marks: bool = True,
                   cut_mark_mm: float = 8.0,
                   punch: dict | None = None,
                   pad_blank: int = 0,
                   one_sig: bool = False) -> dict:
    """小册子拼版。

    cut_marks / cut_mark_mm 只对 book_size="A6" 有效：中线左右纸边各画一条
    cut_mark_mm 长的裁切线。A5 是对折成书，不需要裁，这两个参数会被忽略。

    punch：打孔标记 {count, edge_mm, dot_mm, foldline, both_sides}，None 或 count<2 不画。
    点画在折缝（竖直中线）上，按每一折的段对称排；默认只画对折后露在外面那一面。

    pad_blank：在"跳过前几页/起始页"之后的那一段前后，各补 pad_blank 张真空白页
    （整本前后各补一次，不是每帖都补）。

    one_sig：只对 A6 有效。整本当成一帖（不分帖），这样整叠一刀切开后
    "上半叠放到下半叠上"就是整本对半分。注意：一帖 = 全书一次折叠/装订，
    页数多了骑马钉撑不住，得锁线或分册。
    """
    src = fitz.open(src_path)
    pad = max(0, int(pad_blank))
    offset = skip + (start_page - 1)
    extra = 0
    if book_size == "A6":
        # 总张数也得是偶数（一张 A4 装两页）；单数就在末尾补 4 页，
        # 否则末帖会有一页没有配对的下半，切开后是半张废纸
        eff = max(0, len(src) - offset) + 2 * pad
        if eff and math.ceil(eff / 4) % 2:
            extra = 4
    if pad or extra:
        padded = _pad_blank_pages(src, offset, pad, extra)
        src.close()
        src = padded
        skip, start_page = 0, 1          # 已经截过前段，偏移不能再算一遍
    # A6 一张 A4 要装两页（上半前半叠、下半后半叠），帖内张数得成双，
    # 单数会白掉半张纸，所以按偶数张分帖
    if book_size == "A6":
        max_sheets = max(2, int(max_sheets) // 2 * 2)
        if one_sig:
            max_sheets = 10 ** 6          # 不分帖：整本一帖，整叠一刀切完就是对半分
    plan = booklet_plan(len(src), max_sheets, skip, start_page,
                        split_signatures_a6 if book_size == "A6" else None)
    out = fitz.open()
    gutter = 0.0          # A4 横向的一半正好是 A5，中缝不留白
    margin = margin_mm * MM
    total = sum(len(p["sheets"]) for p in plan) or 1
    done = 0
    blanks = 0
    po = _punch_opts(punch)
    show_punch = po["count"] >= 2
    punch_dots = 0

    # 小册子用 A4 横向：对折后每半张正好是 A5（148×210mm = 419.5×595.3pt）
    sheet_w, sheet_h = A4_H, A4_W
    cw = (sheet_w - gutter) / 2
    _pw, _ph = src[0].rect.width, src[0].rect.height
    _cells = [fitz.Rect(0, 0, cw, sheet_h), fitz.Rect(cw + gutter, 0, sheet_w, sheet_h)]

    for sig in plan:
        for sheet in sig["sheets"]:
            page = out.new_page(width=sheet_w, height=sheet_h)
            cells = [fitz.Rect(0, 0, cw, sheet_h),
                     fitz.Rect(cw + gutter, 0, sheet_w, sheet_h)]
            front, back = sheet[:2], sheet[2:]

            if binding == "right":
                front = front[::-1]
                back = back[::-1]
            if mirror:
                back = back[::-1]

            # 左半贴右边（中缝），右半贴左边 —— 跨页大图对折后中间不留缝
            aligns = ("right", "left")
            segs = punch_segments(sheet_h, book_size) if show_punch else []
            for cell, pno, ha in zip(cells, front, aligns):
                _draw(page, src, cell, pno, sig, mode, margin, h_align=ha)
            # 打孔点必须在 new_page 之前画完：这版 PyMuPDF 里 out.new_page() 会把
            # 之前拿到的 Page 变成孤儿（parent=None），之后再往上画就报 is_pdf 的错
            if show_punch and book_size != "A6":
                punch_dots += draw_punch_marks(page, cw + gutter / 2, segs,
                                               po["count"], po["edge_mm"] * MM,
                                               po["dot_mm"] * MM, fold_line=po["foldline"])
            page2 = out.new_page(width=sheet_w, height=sheet_h)
            for cell, pno, ha in zip(cells, back, aligns):
                _draw(page2, src, cell, pno, sig, mode, margin, h_align=ha)
            # A6 要等合成竖版 A4 时才画（那一版会把 A5 整面缩小重排，先画会错位）
            if show_punch and book_size != "A6" and po["both_sides"]:
                punch_dots += draw_punch_marks(page2, cw + gutter / 2, segs,
                                               po["count"], po["edge_mm"] * MM,
                                               po["dot_mm"] * MM, fold_line=po["foldline"])
            blanks += sum(1 for p in sheet if p is None or p > sig["count"])
            done += 1
            if progress:
                progress(done, total)
    sheets_total = sum(len(p["sheets"]) for p in plan)
    if book_size == "A6":
        final, punch_dots = _a6_from_a5(out, [len(p["sheets"]) for p in plan],
                                        cut_marks=cut_marks, cut_mark_mm=cut_mark_mm,
                                        punch=punch)
        out.close()
        out = final
        sheets_total = len(out) // 2
        pages_total = len(out)
    else:
        pages_total = sheets_total * 2

    out.save(out_path, garbage=1, deflate=True)
    out.close()
    src.close()
    return {"signatures": len(plan), "sheets": sheets_total,
            "pages": pages_total, "blanks": blanks,
            "groups": [p["count"] for p in plan], "size": book_size,
            "cut_marks": bool(cut_marks and cut_mark_mm > 0 and book_size == "A6"),
            "cut_mark_mm": cut_mark_mm if book_size == "A6" else 0.0,
            "punch": po if show_punch else None,
            "punch_dots": punch_dots,
            "pad_blank": pad,
            "one_sig": bool(one_sig and book_size == "A6"),
            "margins_mm": _edge_margins(_cells, (("right", "center"), ("left", "center")),
                                        sheet_w, sheet_h, _pw, _ph, margin, True)}


def _draw(dst, src, cell, pno, sig, mode, margin, rotate=0, h_align="center", v_align="center"):
    if pno is None or pno > sig["count"]:
        return
    idx = sig["offset"] + pno - 1
    if idx < 0 or idx >= len(src):
        return
    place_page(dst, src, idx, cell, mode=mode, margin=margin, rotate=rotate,
               h_align=h_align, v_align=v_align)


def impose_fourstack(src_path: str, out_path: str, binding: str = "left",
                     mode: str = "contain", margin_mm: float = 0.0,
                     skip: int = 0, start_page: int = 1,
                     progress: ProgressCb = None) -> dict:
    src = fitz.open(src_path)
    order, sheets, _ = fourstack_order(len(src), skip, start_page)
    out = fitz.open()
    gutter = 10.0
    cw = (A4_W - gutter) / 2
    ch = (A4_H - gutter) / 2
    cells = [fitz.Rect(0, 0, cw, ch), fitz.Rect(cw + gutter, 0, A4_W, ch),
             fitz.Rect(0, ch + gutter, cw, A4_H), fitz.Rect(cw + gutter, ch + gutter, A4_W, A4_H)]
    cell_aligns = (("right", "bottom"), ("left", "bottom"),
                   ("right", "top"), ("left", "top"))
    margin = margin_mm * MM
    _pw, _ph = src[0].rect.width, src[0].rect.height
    blanks = 0
    for s in range(sheets):
        chunk = order[s * 8:(s + 1) * 8]
        for side, half in enumerate((chunk[:4], chunk[4:])):
            page = out.new_page(width=A4_W, height=A4_H)
            # 与旧版一致：左装订时正面转 0/2 格，背面转 1/3 格（右装订相反）
            rotate_groups = (0, 2) if side == 0 else (1, 3)
            if binding != "left":
                rotate_groups = tuple(g for g in range(4) if g not in rotate_groups)
            for gi, (cell, pno) in enumerate(zip(cells, half)):
                if pno is None:
                    blanks += 1
                    continue
                rot = 180 if gi in rotate_groups else 0
                ha, va = cell_aligns[gi]
                place_page(page, src, pno, cell, mode=mode, margin=margin, rotate=rot,
                           h_align=ha, v_align=va)
        if progress:
            progress(s + 1, sheets)
    out.save(out_path, garbage=1, deflate=True)
    out.close(); src.close()
    return {"sheets": sheets, "pages": sheets * 2, "blanks": blanks,
            "margins_mm": _edge_margins(cells, cell_aligns, A4_W, A4_H,
                                        _pw, _ph, margin, True)}


def _edge_margins(cells, aligns, paper_w, paper_h, pw, ph, m, inset):
    """按真实摆放算出内容离纸边的距离（mm），并区分内边/外口。

    内边贴中线、外口吃掉全部余量，所以四边不再等距 —— 界面要能说出这两组数。
    """
    edges = []
    for cell, (ha, va) in zip(cells, aligns):
        r = fitz.Rect(cell)
        if inset and m:
            r = fitz.Rect(r.x0 + m, r.y0 + m, r.x1 - m, r.y1 - m)
        box = _fit_box(r, pw, ph, ha, va)
        edges.append((box.y0, paper_h - box.y1, box.x0, paper_w - box.x1))
    top = min(e[0] for e in edges)
    bottom = min(e[1] for e in edges)
    left = min(e[2] for e in edges)
    right = min(e[3] for e in edges)
    outer_v = max(max(e[0] for e in edges), max(e[1] for e in edges))
    outer_h = max(max(e[2] for e in edges), max(e[3] for e in edges))
    return {"top": top / MM, "bottom": bottom / MM, "left": left / MM, "right": right / MM,
            "inner": m / MM, "outer_v": outer_v / MM, "outer_h": outer_h / MM}


def impose_fourup(src_path: str, out_path: str, layout: str = "A",
                  margin_mm: float = 10.0, start_page: int = 1,
                  progress: ProgressCb = None) -> dict:
    src = fitz.open(src_path)
    order = {"A": [0, 1, 2, 3], "B": [0, 2, 1, 3],
             "C": [2, 0, 3, 1], "D": [1, 0, 3, 2]}[layout]
    margin = margin_mm * MM
    cell_w = (A4_W - 2 * margin) / 2
    cell_h = (A4_H - 2 * margin) / 2
    # 顺序：左上 / 右上 / 左下 / 右下（PyMuPDF 的 y 轴向下）
    cells = [fitz.Rect(margin, margin, margin + cell_w, margin + cell_h),
             fitz.Rect(margin + cell_w, margin, margin + 2 * cell_w, margin + cell_h),
             fitz.Rect(margin, margin + cell_h, margin + cell_w, margin + 2 * cell_h),
             fitz.Rect(margin + cell_w, margin + cell_h, margin + 2 * cell_w, margin + 2 * cell_h)]
    # 内边贴中线、空白全赶到外口：跨页图拼起来中间不断开
    cell_aligns = (("right", "bottom"), ("left", "bottom"),
                   ("right", "top"), ("left", "top"))
    out = fitz.open()
    start = max(start_page - 1, 0)
    groups = list(range(start, len(src), 4)) or [start]
    _rep = None
    for gi, base in enumerate(groups):
        page = out.new_page(width=A4_W, height=A4_H)
        for slot, off in enumerate(order):
            pno = base + off
            if pno < len(src):
                # 边距已经在格子上扣过了，这里不再叠加隐藏边距（原来多扣 3pt，填 0 也贴不到边）
                ha, va = cell_aligns[slot]
                place_page(page, src, pno, cells[slot], mode="contain", margin=0,
                           h_align=ha, v_align=va)
                if _rep is None:
                    pw, ph = src[pno].rect.width, src[pno].rect.height
                    # 格子已经按边距缩过了（inset=False），整张纸当作 2×2 的好算
                    _rep = _edge_margins(cells, cell_aligns, A4_W, A4_H,
                                         pw, ph, margin, False)
        if progress:
            progress(gi + 1, len(groups))
    out.save(out_path, garbage=1, deflate=True)
    out.close(); src.close()
    return {"sheets": len(groups), "pages": len(groups),
            "margins_mm": _rep or {}}


def impose_a5a4(src_path: str, out_path: str, rotate: bool = True,
                mode: str = "contain", margin_mm: float = 0.0,
                progress: ProgressCb = None) -> dict:
    src = fitz.open(src_path)
    n = len(src)
    half = n // 2
    part1 = half if half % 2 == 0 else half + 1
    iterations = max(part1, n - part1)
    margin = margin_mm * MM
    out = fitz.open()
    pw, ph = src[0].rect.width, src[0].rect.height
    if rotate:
        pw, ph = ph, pw
    _rep = _edge_margins([fitz.Rect(0, 0, A4_W, A4_H / 2)], [("center", "center")],
                         A4_W, A4_H / 2, pw, ph, margin, True)
    for i in range(iterations):
        page = out.new_page(width=A4_W, height=A4_H)
        top = fitz.Rect(0, 0, A4_W, A4_H / 2)
        bottom = fitz.Rect(0, A4_H / 2, A4_W, A4_H)
        if i < part1:
            place_page(page, src, i, top, mode=mode, margin=margin,
                       rotate=(90 if rotate else 0))
        if part1 + i < n:
            place_page(page, src, part1 + i, bottom, mode=mode, margin=margin,
                       rotate=(90 if rotate else 0))
        if progress:
            progress(i + 1, iterations)
    out.save(out_path, garbage=1, deflate=True)
    out.close(); src.close()
    return {"sheets": iterations, "pages": iterations,
            "blanks": iterations * 2 - n,
            "margins_mm": _rep}


def add_page_numbers(src_path: str, out_path: str, start: int = 1,
                     fmt: str = "{n}", pos: str = "bottom-center",
                     font_size: float = 10.0, margin_mm: float = 12.0,
                     mirror: bool = False, skip: int = 0,
                     color: tuple = (0, 0, 0),
                     progress: ProgressCb = None) -> dict:
    """给每页加页码。

    fmt: {n} 当前页码，{total} 最后一页的页码（都从 start 起算）
    pos: bottom-center（下中）/ bottom-outer（下外侧）/ top-outer（上外侧）
    mirror: 右装订时勾上，外侧左右对调
    skip: 前几页不编号（例如封面）
    """
    doc = fitz.open(src_path)
    total_pages = len(doc)
    margin = margin_mm * MM
    last_no = start + max(0, total_pages - skip) - 1
    added = 0
    count = max(1, total_pages - skip)

    for i in range(skip, total_pages):
        page = doc[i]
        num = start + (i - skip)
        text = fmt.replace("{n}", str(num)).replace("{total}", str(last_no))
        if not text:
            continue
        # 纯 ASCII 的页码（"15" / "- 15 -"）走拉丁字体：china-s 是 CJK 字体，
        # 在 pymupdf 1.24 上会把数字排成全宽，"15" 实际画成 "1 5"（两位以上肉眼可见，
        # 文本层也提取成 "1 5"）。含中文的格式（"第 15 页"）才需要 china-s。
        font = "helv" if text.isascii() else "china-s"
        w = fitz.get_text_length(text, fontname=font, fontsize=font_size)
        r = page.rect
        odd = ((i - skip) % 2 == 0)          # 第一页算奇数页

        if pos == "bottom-center":
            x = (r.width - w) / 2
            y = r.height - margin
        else:
            outer_right = odd
            if mirror:
                outer_right = not outer_right
            x = (r.width - margin - w) if outer_right else margin
            y = (margin + font_size) if pos.startswith("top") else (r.height - margin)

        try:
            page.insert_text((x, y), text, fontname=font,
                             fontsize=font_size, color=color, overlay=True)
            added += 1
        except Exception:
            pass
        if progress:
            progress(i - skip + 1, count)

    doc.save(out_path, garbage=1, deflate=True)
    doc.close()
    return {"pages": total_pages, "numbered": added}


def add_page_numbers_preview(src_path: str, out_path: str, limit: int = 6, **kw) -> dict:
    """预览用：只取前几页编号，参数与正式版一致。"""
    with fitz.open(src_path) as src:
        n = min(limit, len(src))
        tmp = fitz.open()
        tmp.insert_pdf(src, from_page=0, to_page=n - 1)
        tmp_path = out_path + ".src.pdf"
        tmp.save(tmp_path)
        tmp.close()
    try:
        return add_page_numbers(tmp_path, out_path, **kw)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def merge_pdfs(paths: Sequence[str], out_path: str) -> dict:
    out = fitz.open()
    for p in paths:
        with fitz.open(p) as d:
            out.insert_pdf(d)
    out.save(out_path, garbage=1, deflate=True)
    n = len(out)
    out.close()
    return {"pages": n}


def thumbnail(path_or_doc, pno: int = 0, dpi: int = 40) -> bytes:
    doc = path_or_doc if isinstance(path_or_doc, fitz.Document) else fitz.open(path_or_doc)
    pix = doc[pno].get_pixmap(dpi=dpi)
    data = pix.tobytes("png")
    if not isinstance(path_or_doc, fitz.Document):
        doc.close()
    return data
