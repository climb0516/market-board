# Created by 青云 on 2026/10/21.
"""行情快照：指数、重点股票、汇率金价原油速览、A 股行业 / 概念板块，输出 market.json。只用标准库。

页面平时直连东方财富取实时行情，这份快照只在实时接口连不上时兜底，所以字段保持东方财富原样（f2、f3…），前端用同一套解析。
"""
import json, time, urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "market.json"
CONFIG = ROOT / "config.json"
CST = timezone(timedelta(hours=8))
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"}
EM_UT = "fa5fd1943c7b386f172d6893dbfba10b"   # 东方财富行情接口的公开 ut 参数
QFIELDS = "f2,f3,f4,f5,f6,f8,f9,f12,f13,f14,f15,f16,f17,f18,f20,f23,f100,f104,f105,f106,f115,f124"
SECTOR_FIELDS = "f12,f14,f3,f20,f128,f136"
SECTOR_FS = {"industry": "m:90+t:2", "concept": "m:90+t:3"}


def fetch_json(url, timeout=20, retries=2):
    for i in range(retries):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout).read())
        except Exception:
            if i == retries - 1:
                raise
            time.sleep(2)


def quotes(ids):
    out = {}
    for i in range(0, len(ids), 80):
        d = fetch_json(f"https://push2.eastmoney.com/api/qt/ulist.np/get?fltt=2&invt=2&ut={EM_UT}"
                       f"&fields={QFIELDS}&secids={','.join(ids[i:i + 80])}")
        for x in (d.get("data") or {}).get("diff") or []:
            if isinstance(x.get("f2"), (int, float)):      # 取不到的行情返回 "-"，跳过，前端沿用上一份
                out[f"{x['f13']}.{x['f12']}"] = x
    return out


def sectors(fs):
    rows, page = [], 1
    while page <= 8:                                   # 接口每页最多 100 条
        d = (fetch_json(f"https://push2.eastmoney.com/api/qt/clist/get?pn={page}&pz=100&po=1&np=1&fltt=2&invt=2&ut={EM_UT}"
                        f"&fid=f3&fs={fs}&fields={SECTOR_FIELDS}").get("data") or {})
        rows += d.get("diff") or []
        if not d.get("diff") or len(rows) >= d.get("total", 0):
            break
        page += 1
    rows = [r for r in rows if isinstance(r.get("f3"), (int, float))]
    if not rows:
        raise RuntimeError("empty")
    return rows


QQ_BOARD = {"industry": ("hy", "hy2"), "concept": ("gn",)}      # 腾讯证券：申万一级、二级行业；概念


def sectors_qq(kind):
    """腾讯证券板块榜。东方财富时常对 GitHub Actions 整台机器返回 502（重试也没用），这时用它；字段转成东方财富的名字。"""
    rows = {}
    for board in QQ_BOARD[kind]:
        offset = 0
        while offset < 2000:                           # 每页最多 200 条
            d = fetch_json("https://proxy.finance.qq.com/cgi/cgi-bin/rank/pt/getRank"
                           f"?board_type={board}&sort_type=priceRatio&direct=down&offset={offset}&count=200").get("data") or {}
            page = d.get("rank_list") or []
            for x in page:
                if x.get("stock_type") == "BK-GN-FG":  # 「昨日连板」这类风格分组，不算题材
                    continue
                lead = x.get("lzg") or {}
                try:
                    rows[x["code"]] = {"f12": x["code"], "f14": x["name"], "f3": float(x["zdf"]),
                                       "f20": round(float(x["zsz"]) * 1e8),          # 原单位亿元
                                       "f128": lead.get("name") or "", "f136": float(lead["zdf"]) if lead.get("zdf") else None}
                except (KeyError, TypeError, ValueError):
                    continue
            offset += 200
            if not page or offset >= (d.get("total") or 0):
                break
    if not rows:
        raise RuntimeError("empty")
    return sorted(rows.values(), key=lambda x: -x["f3"])


def trade_day_qq():
    """上证指数最近一笔行情的日期（腾讯），东方财富行情没取到时用来标明板块是哪个交易日的。"""
    d = fetch_json("https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=sh000001")["data"]["sh000001"]["data"]["date"]
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}"


LOGO_DIR = ROOT / "logos"


def fmp_symbol(id):
    """东方财富代码 → FinancialModelingPrep 的代码：105.AAPL → AAPL、116.00700 → 0700.HK、1.600519 → 600519.SS。"""
    m, c = id.split(".", 1)
    if m in ("105", "106", "107"):
        return c.replace("_", "-")
    if m in ("116", "128"):
        return str(int(c)).zfill(4) + ".HK"
    if m == "1":
        return c + ".SS"
    return c + (".BJ" if c.startswith(("4", "8", "92")) else ".SZ")


def logos(ids):
    """重点股票的 logo 存进仓库（国内访问海外图床可能慢），已有的不重复下载。"""
    LOGO_DIR.mkdir(exist_ok=True)
    got, miss = 0, []
    for id in ids:
        f = LOGO_DIR / f"{id}.png"
        if f.exists():
            continue
        try:
            req = urllib.request.Request(f"https://financialmodelingprep.com/image-stock/{fmp_symbol(id)}.png", headers=UA)
            data = urllib.request.urlopen(req, timeout=15).read()
            if data[:4] != b"\x89PNG":
                raise RuntimeError("not png")
            f.write_bytes(data)
            got += 1
        except Exception:
            miss.append(id)
    return got, miss


def main():
    cfg = json.loads(CONFIG.read_text("utf-8"))
    prev = {}
    if OUT.exists():
        try:
            prev = json.loads(OUT.read_text("utf-8"))
        except Exception:
            prev = {}
    now = datetime.now(CST).isoformat(timespec="seconds")
    sources = []

    ids = [it["id"] for g in cfg["indices"] for it in g["items"]] + [it["id"] for it in cfg["quick"]]
    ids += [i for group in cfg["stocks"].values() for i in group]
    ids = [i for i in dict.fromkeys(ids) if not i.startswith("coinbase.")]
    q = dict(prev.get("quotes", {}))
    got = {}
    try:
        got = quotes(ids)
        q.update(got)
        sources.append({"name": "行情快照", "ok": bool(got), "count": len(got), "error": "" if got else "empty"})
    except Exception as e:
        sources.append({"name": "行情快照", "ok": False, "count": 0, "error": str(e)[:160]})
    q = {k: v for k, v in q.items() if k in ids}     # 名单里删掉的不再保留

    # 板块行情属于哪个交易日：看上证指数的行情时间；都取不到就不写，页面改显示抓取时间
    sh = got.get("1.000001", {}).get("f124")
    trade = datetime.fromtimestamp(sh, CST).strftime("%Y-%m-%d") if isinstance(sh, (int, float)) and sh > 0 else None
    if not trade:
        try:
            trade = trade_day_qq()
        except Exception:
            pass
    sec, meta = dict(prev.get("sectors", {})), dict(prev.get("sectors_meta", {}))
    for kind, fs in SECTOR_FS.items():
        name, errs = f"A 股{'行业' if kind == 'industry' else '概念'}板块", []
        for src, fn in (("东方财富", lambda: sectors(fs)), ("腾讯证券", lambda: sectors_qq(kind))):
            try:
                sec[kind] = fn()
                meta[kind] = {"source": src, "fetched": now, "trade": trade}
                sources.append({"name": name, "ok": True, "count": len(sec[kind]), "via": src, "updated": now,
                                "error": "", "note": "；".join(errs)})
                break
            except Exception as e:
                errs.append(f"{src} {str(e)[:80]}")
        else:                                          # 都失败：沿用上一份，meta 里仍是上一份的日期
            sources.append({"name": name, "ok": False, "count": 0, "updated": meta.get(kind, {}).get("fetched"), "error": "；".join(errs)})

    got, miss = logos([i for group in cfg["stocks"].values() for i in group])
    sources.append({"name": "股票 logo", "ok": not miss, "count": got, "error": "、".join(miss)})

    data = {"updated": now, "quotes": q, "sectors": sec, "sectors_meta": meta, "sources": sources}
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print(f"→ market.json：行情 {len(q)}/{len(ids)}，板块 " + "、".join(f"{k} {len(v)}" for k, v in sec.items()),
          "；失败：", [s["name"] for s in sources if not s["ok"]])


if __name__ == "__main__":
    main()
