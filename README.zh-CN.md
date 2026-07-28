# veilmark

**隐形、可纠错、带认证的文本水印库。**

[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/jiangmuran/veilmark/actions/workflows/ci.yml/badge.svg)](https://github.com/jiangmuran/veilmark/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/veilmark.svg)](https://pypi.org/project/veilmark/)
[![Python](https://img.shields.io/pypi/pyversions/veilmark.svg)](https://pypi.org/project/veilmark/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

把一段短信息藏进文档里,文档读起来和原来一模一样;然后即使文本被删掉三分之一,
也能把信息取回来,并且能确定取回来的东西是不是真的。

```python
import veilmark

marked = veilmark.embed(document, "issued-to:alice", password="hunter2").text
# 在任何编辑器、浏览器或 PDF 里,`marked` 看起来都和 `document` 完全一致。

veilmark.extract(marked, password="hunter2").watermark
# 'issued-to:alice'
```

---

## 为什么要再写一个

大多数零宽字符水印库做的是同样的三件事,也共享同样的三个失效模式:

| 常见做法 | 问题出在哪 |
| --- | --- |
| 一整段连续的零宽字符 | 把它所在的那段删掉,水印就没了。没有任何优雅降级,要么完好要么全毁。 |
| 用 XOR 或裸哈希充当"加密" | 你分不清"这里没有水印"、"密码错了"和"载荷被人改过"。所有失败看起来都是一堆乱码。 |
| 用 U+FEFF 或 ZWJ 当载体 | U+FEFF 是字节序标记,会被管线里一半的工具吃掉。ZWJ 会改变 emoji 和阿拉伯文/印度系文字的渲染——它不是隐形的,它是**有语义的**。 |

veilmark 逐条针对性地解决:

- **抗损坏。** 载荷被切成分片,用 Reed–Solomon 纠删码保护,并**散布到整篇文档**。
  `k + m` 个分片中任意 `k` 个就能重建原文。在最高档位下,删掉三分之二的文本仍
  可恢复。
- **真正的密码学。** PBKDF2-SHA256(20 万轮)派生密钥,AES-256-GCM 加密,每条消息
  一个全新的盐。AEAD 认证标签让"没有水印"、"密码错误"和"被篡改"成为三个可区分
  的答案。
- **语义惰性的载体。** 默认字母表是 Unicode 变体选择符——现有隐形字符里语义最惰性
  的一组。它们不阻断换行、不影响文字塑形、不会把 emoji 粘连成序列,也不会被误认为
  BOM。
- **自描述。** 解码时只需要密码。字母表由文本中实际出现的字符识别出来;其余每个参数
  都装在一个受 CRC 保护、并在文档中多处复制的控制帧里。

## 安装

```bash
pip install veilmark
```

需要 Python 3.10+。仅一个依赖:[`cryptography`](https://cryptography.io)。

## 快速上手

### 作为库使用

```python
import veilmark

document = open("report.md", encoding="utf-8").read()

# 嵌入。除了水印本身,所有参数都是可选的。
result = veilmark.embed(document, "issued-to:alice", password="hunter2")
print(result.text)  # 打过水印的文档
print(result.stats.added_points)  # 一共加了多少个字符
print(result.stats.loss_tolerance)  # 0.5 表示丢一半分片仍能恢复

# 提取,只需要密码。
got = veilmark.extract(result.text, password="hunter2")
if got:  # 只有 status == 'ok' 时为真
    print(got.watermark)  # 'issued-to:alice'

# 不用密码也能查看基本情况。
info = veilmark.detect(result.text)
print(info.status)  # 'recoverable'
print(info.encrypted, info.k, info.m, info.shards_found)

# 还原成原文。
assert veilmark.remove(result.text) == document
```

### 命令行

```bash
# 嵌入,也可以直接读 stdin 写 stdout
veilmark embed "issued-to:alice" -i report.md -o marked.md -p hunter2

# 取回水印
veilmark extract -i marked.md -p hunter2
# issued-to:alice

# 不用密码查看
veilmark detect -i marked.md --json

# 移除水印
veilmark strip -i marked.md -o clean.md
```

密码可以来自 `--password`、`--password-file` 或环境变量 `$VEILMARK_PASSWORD`。
推荐用后两种:写在 `--password` 里的口令会出现在进程列表中,机器上的任何用户都能
看到。

退出码让脚本无需解析输出就能分支处理:

| 退出码 | 含义 |
| --- | --- |
| `0` | 成功;对 `extract` 而言表示水印已取回并通过认证 |
| `1` | 用法错误、输入不可读,或水印放不下 |
| `2` | 文本中没有水印 |
| `3` | 有水印,但损失过多无法重建 |
| `4` | 已重建,但密码错误或未提供密码 |

## 工作原理

嵌入是一条流水线,提取则是把它反着跑一遍。

```
水印字符串
  -> 压缩      ASCII-7 打包 或 raw deflate,取更小的那个
  -> 加密      PBKDF2-SHA256(20 万轮) -> AES-256-GCM,每条消息一个新盐
  -> 分片      带长度前缀的载荷切成 12 字节一片
  -> RS 编码   k 个数据分片 -> k + m 个分片;任意 k 个即可重建
  -> 成帧      分片 = [序号][12 字节];控制帧 = [0xFF][标志][k][m][crc8]
  -> 承载      作为隐形字符散布到整篇文档
```

**压缩**两种方式都会尝试,只有确实变小了才采用;一个标志位记录实际用了哪种变换。
5000 个相同字符的水印经 deflate 后只有几十字节,能轻松放下。

**加密**为每条消息从一个随机的 8 字节盐派生全新密钥。这正是那个固定的全零 GCM
nonce 之所以安全的原因:任何 `(密钥, nonce)` 组合都不会被重复使用,而省掉 nonce
换回了 12 字节的载荷空间。标签长度**故意不**写进头部——密钥派生才是开销大头,所以
veilmark 只派生一次,让 GCM 自己去否决错误的长度。

**分片与纠删码**是抗损坏能力的来源。这里用的是 GF(2^8) 上的系统化 Cauchy
Reed–Solomon 码:`k × k` 单位矩阵叠加一个 `m × k` 的 Cauchy 矩阵。Cauchy 矩阵的
任意方子矩阵都非奇异,因此 `n` 行中**任意** `k` 行都线性无关——这就是 MDS 性质。
由于每个分片都自带序号,被删掉的一段文本属于**擦除**(位置已知)而非**错误**
(位置未知),而擦除译码用 `m` 个校验分片能修复 `m` 处损失,纠错译码则只能修复
`m/2` 处。同样的开销,双倍的覆盖范围。

**散布**和编码同样重要。连续的一整段既容易被一眼看出,也会因为删掉一个段落而整体
消失。veilmark 把分片分散到全文,并把复制出的控制帧**交错**排布而不是全堆在开头
——否则删掉前三分之一就会带走参数的每一份副本,于是即便所有分片都还在,解码器也只
能报告"没有水印"。

### 载体字母表

三套字母表的大小都是 2 的幂且能整除 8 比特,因此字节到符号的映射没有任何填充。它们
是互不相交的码点集合,这正是解码器仅凭文本本身就能识别出字母表的原因。

| 字母表 | 码点 | 比特/符号 | 每字节字符数 | 适用场景 |
| --- | --- | --- | --- | --- |
| `compat` | U+200B–U+200D, U+2060 | 2 | 4 | 追求最广的平台存活率;经典零宽字符集 |
| `standard` *(默认)* | U+FE00–U+FE0F | 4 | 2 | 绝大多数情况。惰性、单码元、留存率高 |
| `dense` | U+FE00–U+FE0F, U+E0100–U+E01EF | 8 | 1 | 输出最短,但第 14 平面字符在传输中更容易被剥离 |

### 纠错等级

`m = ceil(k * t / (1 - t))`,其中 `t` 是允许丢失的分片比例。

| 等级 | 可容忍损失 | 开销 |
| --- | --- | --- |
| `L` | 20% | 最低 |
| `M` | 33% | 低 |
| `Q` | 50% | 中等 |
| `H` | 66% | 最高 |
| `auto` *(默认)* | 按占比自动选择 | — |

`auto` 会根据水印在文档中所占的比例来选等级。长文档能不知不觉地吸收大量冗余,短文档
则不能——在短文档上强行用 `H`,会让水印比它保护的正文还臃肿。

### 全半角通道(可选)

U+0021–U+007E 之间的每个 ASCII 字符,在 U+FF01–U+FF5E 都有一个全角孪生字符。两种形态
构成一个 1 比特的槽位——不插入任何东西,只是原地替换已有字符。

它的带宽是每个标点 1 比特,一个段落也就几十比特,远不够单个分片所需的约 100 比特。
因此它**不**承载可恢复的水印副本。它用 3–11 字节承载的是载荷的**指纹**,其价值在于
失效模式与主载体正交:

- 剥离所有格式字符会彻底摧毁隐形通道,却对这个通道毫发无伤——于是一份被清洗过的
  副本仍然可以被证明打过水印,并与它当初被发放的那一份对上号。
- 反过来,NFKC 规范化会把全角折回半角,抹掉这个通道,却不影响隐形通道。

当两个通道都存活时,veilmark 会交叉校验:如果有人把一份副本的隐形水印嫁接到另一份
副本的正文上,`fingerprint_matches` 就会是 false。

```python
r = veilmark.embed(doc, "issued-to:alice", width="punct", password="k")
r.stats.width_switched  # 有多少字符的形态发生了可见变化
```

**这个通道会让文本产生可见变化。** 它会覆盖作者本人对全角/半角标点的选择,而且
`remove()` 无法撤销——没有任何地方记录原来是什么形态。它默认关闭,除非你确实需要
抵抗格式字符剥离,否则应保持关闭。

### Markdown 安全性

默认情况下,veilmark 拒绝插入到任何会改变 Markdown 渲染结果的位置:围栏代码块内、
行内代码段内、链接与图片的目标地址内,以及块级标记(`#`、`-`、`>`、`|`、`1.`、
分隔线)之前。对于不涉及这些的纯文本,可以传 `protect_markdown=False`。

它同样不会紧跟在 emoji 之后插入——那里的变体选择符会被当作显示形态开关吸收掉;在
`dense` 字母表下也不会紧跟在汉字之后插入,因为第 14 平面的选择符会与汉字组成合法的
表意文字变体序列(IVS)。反过来,你文本里已有的 emoji 显示选择符和汉字 IVS 序列会被
识别为真实内容而原样保留。

## API 参考

### `embed(text, watermark, *, password='', ecc='auto', alphabet='standard', tag_bits=64, width=False, protect_markdown=True) -> EmbedResult`

| 参数 | 默认值 | 含义 |
| --- | --- | --- |
| `password` | `''` | 空字符串表示**不加密**,仅做混淆。请在你的界面上如实说明这一点。 |
| `ecc` | `'auto'` | `'L'`、`'M'`、`'Q'`、`'H'` 或 `'auto'` |
| `alphabet` | `'standard'` | `'compat'`、`'standard'` 或 `'dense'` |
| `tag_bits` | `64` | AES-GCM 认证标签长度:`64` 或 `128` |
| `width` | `False` | `False`、`'punct'` 或 `'all'`——是否把指纹镜像到全半角通道 |
| `protect_markdown` | `True` | 让水印避开代码段、围栏、链接目标和块级标记 |

返回 `EmbedResult(text, stats)`。可能抛出 `EmptyWatermarkError`、
`WatermarkTooLongError` 或 `UnknownAlphabetError`,它们都继承自 `VeilmarkError`。

对已有水印的文本再次嵌入是**替换**,而不是叠加。

`stats` 是一个 `EmbedStats`,包含 `alphabet`、`ecc`、`k`、`m`、`shards`、
`control_replicas`、`encrypted`、`compressed`、`payload_bytes`、`original_points`、
`final_points`、`added_points`、`added_utf8_bytes`、`width_slots`、
`width_capacity_bytes`、`width_bytes`、`width_switched`、`loss_tolerance` 和
`occupancy`。调用 `.as_dict()` 可得到普通字典。

### `extract(text, *, password='') -> ExtractResult`

`ExtractResult.status` 是以下之一:

| 状态 | 含义 |
| --- | --- |
| `'ok'` | 已解码并通过认证,水印在 `watermark` 字段里 |
| `'none'` | 这里没有水印 |
| `'scrubbed'` | 隐形载体已被清除,但全半角指纹仍然存活 |
| `'damaged'` | 有水印,但丢失的分片太多,无法重建 |
| `'locked'` | 已重建,但 AEAD 拒绝了它——密码错误,或载荷被改动过 |
| `'corrupt'` | 已重建并解封,但字节内容不构成合法的水印 |

只有 `status == 'ok'` 时结果才为真值,所以 `if veilmark.extract(...):` 是符合直觉的
写法。`needs_password` 用来区分"你没给密码"和"你给的密码不对"。当全半角指纹存在时,
`fingerprint_matches` 说明两个通道描述的是否是同一份副本。

`'locked'` **故意不**区分密码错误与载荷被改。一个能区分这两者的 AEAD 会泄露关于密钥
的信息。

### `detect(text) -> DetectResult`

不用密码就能了解到的一切:`status`(`'none'`、`'scrubbed'`、`'damaged'` 或
`'recoverable'`)、`alphabet`、`encrypted`、`compressed`、`width_channel`、`k`、`m`、
`shards_found`、`shards_needed`、`loss_tolerance`、`lost`、`control_replicas`、
`carrier_runs` 和 `fingerprint`。

### `remove(text) -> str`

剥离属于我们的载体字符,还原原文。你文本里合法的变体序列会被保留。全半角通道的形态
切换**无法**还原。

## 局限与非目标

**这不是能抵御有备而来的对手的强健水印。** 任何知道该方案的人都可以直接调用
`remove()`。它能扛住的是**无意的**损坏——编辑、摘录、删段、在大多数编辑器间复制粘贴
——而不是蓄意攻击。如果你的威胁模型里包含主动试图剥离水印的人,那这个工具不合适,
其他任何隐形字符方案也一样不合适。

**并非所有渠道都会保留隐形字符。** 有些平台会在粘贴时剥离格式字符;纯文本邮件、
`NFKC` 规范化和激进的消毒器都会破坏载体的一部分。这正是全半角通道存在的意义,也是
`detect()` 把 `'scrubbed'` 单列为一种状态的原因。

**容量是有上限的。** 硬上限是压缩加密后 3046 字节的载荷。实际使用中水印应该很短——
一个标识符、一个接收方、一个时间戳。水印越长需要的分片越多,分片越多需要的插入位置
越多,而一篇文档的插入位置是有限的。

**不设密码就没有机密性。** 当 `password=''` 时载荷仅被混淆:任何了解格式的人都能
直接读出来。API 允许这样用,是因为在非对抗场景下混淆确实有用,但请在界面上如实说明,
不要暗示一个并不存在的安全属性。

## 伦理

给文本打水印,意味着把一个标识符放进一份别人可能会继续转发的东西里。用于追溯自己的
文档、标注 AI 生成内容、证明自己作品的来源,这些都是正当的。**不**正当的是在当事人
不知情的情况下暗中追踪他们;在许多法域,隐蔽的身份标识还会触发隐私法和劳动法上的
义务。

如果你嵌入的水印标识了接收方,请告知对方。`detect()` 的存在有一部分原因就在这里:
任何人都可以在没有密码的情况下检查自己收到的文档。

## 参与开发

```bash
git clone https://github.com/jiangmuran/veilmark
cd veilmark
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

pytest              # 测试
ruff check .        # 代码检查
```

### 跨实现测试

veilmark 移植自
[jmr-typebox](https://github.com/jiangmuran/jmr-typebox) 中的文本水印模块,而线格式
就是两者之间的契约:任一实现写出的水印,另一实现必须能读出来。把 `VEILMARK_JS_SRC`
指向参考实现的源码目录即可运行这些检查:

```bash
VEILMARK_JS_SRC=../jmr-typebox/src/features/text pytest tests/test_interop.py
```

当 Node 或参考源码不存在时,这些测试会自动跳过。

## 致谢

设计与参考实现来自 **jmr-typebox** 中的文本水印工具。veilmark 是它的独立 Python 版本。

## 许可证

[MIT](LICENSE)
