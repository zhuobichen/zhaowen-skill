# -*- coding: utf-8 -*-
"""技术稿写法自查：em dash、AI 腔词、句长/段长方差、末节占比。

用法:
    python check_style.py <文章.md>
    python check_style.py <文章.md> --strict     # 有任一项不达标就 exit 1

判据来自 references/writing-method.md（richtabor/agent-skills · technical-writing）。
frontmatter（--- 包起来的 YAML）和代码块不计入统计。
"""
import argparse
import re
import statistics
import sys

# 高确定性 AI 腔中文词。英文原表见 references/writing-method.md，
# 这里是中文稿里最常见的对应物。
BANNED = [
    '赋能', '抓手', '闭环', '底层逻辑', '值得注意', '综上', '总而言之', '在当今',
    '随着', '不仅', '范式', '壁垒', '护城河', '极大', '显著', '充分', '非常',
    '十分', '进一步', '从而', '助力', '打造', '赋予', '洞见', '洞察', '深入',
    '剖析', '全方位', '一站式', '生态', '众所周知', '毋庸置疑', '一言以蔽之',
]

MIN_STDEV = 10.0      # 句长标准差下限（字）
MAX_CONCLUSION = 0.20  # 末节占比上限


def split_frontmatter(raw):
    if raw.startswith('---'):
        parts = raw.split('---', 2)
        if len(parts) == 3:
            return parts[2]
    return raw


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('path')
    ap.add_argument('--strict', action='store_true', help='不达标时 exit 1')
    args = ap.parse_args()

    raw = open(args.path, encoding='utf-8').read()
    body = split_frontmatter(raw)

    fail = []

    # em dash（中文习惯写两个，按「处」而不是按字符数）
    dashes = [body[:m.start()].count('\n') + 1 for m in re.finditer('—+', body)]
    if dashes:
        fail.append('em dash %d 处：行 %s' % (len(dashes), dashes[:12]))

    # AI 腔词
    hits = []
    for w in BANNED:
        for m in re.finditer(w, body):
            hits.append((w, body[:m.start()].count('\n') + 1))
    if hits:
        fail.append('AI 腔词 %d 处：%s' % (len(hits), hits[:10]))

    # 句长 / 段长（去掉代码块与行内代码）
    prose = re.sub(r'```.*?```', '', body, flags=re.S)
    prose = re.sub(r'`[^`]*`', 'X', prose)
    sents = [s.strip() for s in re.split(r'[。！？\n]', prose) if len(s.strip()) > 3]
    slen = [len(s) for s in sents]
    paras = [p.strip() for p in prose.split('\n')
             if p.strip() and not p.strip().startswith('#')]
    plen = [len(p) for p in paras]
    total = len(re.sub(r'\s', '', prose))

    if len(slen) >= 5:
        sd = statistics.pstdev(slen)
        if sd < MIN_STDEV:
            fail.append('句长标准差 %.1f < %.0f（通篇一个节奏）' % (sd, MIN_STDEV))
        print('句数 %d  中位 %d  均值 %.1f  标准差 %.1f  (min %d / max %d)'
              % (len(slen), statistics.median(slen), statistics.mean(slen), sd,
                 min(slen), max(slen)))
    if plen:
        print('段数 %d  最短 %d  中位 %d  最长 %d'
              % (len(plen), min(plen), statistics.median(plen), max(plen)))

    # 末节占比
    secs = re.split(r'\n## ', body)
    if len(secs) > 1:
        last = re.sub(r'```.*?```', '', secs[-1], flags=re.S)
        last_n = len(re.sub(r'\s', '', last))
        share = last_n / max(total, 1)
        print('末节占比 %.0f%%（%d 字）' % (share * 100, last_n))
        if share > MAX_CONCLUSION:
            fail.append('末节占比 %.0f%% > %.0f%%（总结腔）' % (share * 100, MAX_CONCLUSION * 100))

    print('正文（去空白）%d 字' % total)

    if fail:
        print('\n不达标：')
        for f in fail:
            print('  - ' + f)
        if args.strict:
            return 1
    else:
        print('\n全部通过。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
