import pytest

PROSE = (
    "Chapter one opens on a quiet harbour, where the tide keeps its own schedule.\n"
    "The second paragraph wanders inland, past orchards and a shuttered mill.\n"
    "A third turns back toward the water, and the light on it has changed again.\n"
    "The last leaves the reader on the pier, waiting for a boat that may not come."
)

CJK_PROSE = (
    "本季度的产品规划草稿，供团队内部讨论。营收同比增长 23%，毛利率维持在 41% 左右。\n"
    "第二段：渠道结构调整基本完成，线上占比首次超过线下。\n"
    "第三段：下一步的重点是把履约成本压下来，并把复购率做到行业平均线以上。\n"
    "第四段：附录中列出了各区域的明细数据，供各位在会前提前熟悉。"
)

# A host with enough punctuation to give the width channel room to work.
PUNCTUATED = (
    "Q1 notes, for the record: revenue up 23%; margin at 41%. Read on."
    " Channel mix changed; online > offline now. Next: cut delivery cost, lift repeat rate."
    " Appendix (A) lists per-region detail, so read it before the meeting, please, thanks!"
)


@pytest.fixture
def prose():
    return PROSE


@pytest.fixture
def cjk_prose():
    return CJK_PROSE


@pytest.fixture
def punctuated():
    return PUNCTUATED
