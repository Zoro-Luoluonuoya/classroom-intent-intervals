# 事件级候选人工复核表

来源：`data/parallel/event_label_draft_017_v1/threshold_0ms.csv`

状态：**草稿候选，不是正式事件级真值**。所有行都必须人工判定；`end_ms` 只是候选分组内最后一个 ASR 片段的终点，不是学生应答结束时间。

## 汇总

- 候选事件：34
- 多片段候选：4
- 高优先级复核：19
- 复核批次：4
- 当前进度：批次 1 9/9；批次 2 8/8；批次 3 9/9；批次 4 8/8；全表 34/34
- 第二批干跑：5 条事件、4 条排除（#10/#13/#14/#17）
- 第三批干跑：7 条事件、2 条排除（#20/#26）；#21 已改为站立、起点 12:45.8
- 第四批干跑：5 条事件、5 条排除（#28/#30/#32/#33/#34）
- 整表冻结：24 条事件、13 条候选排除，见 `data/labels/017_events_frozen.csv`

## 填写方式

1. 打开同目录 `review.csv`；
2. 每行填写 `human_is_event`：`1` 表示计入目标互动，`0` 表示不计入；
3. 判 `1` 时必填 `human_intent_types`（`invite_hand_raise`、`invite_stand_answer`、`invite_answer_unspecified` 之一或分号分隔多标签）和 `true_end_ms`（回听后学生应答结束的毫秒时间）；
4. `human_start_ms` 可选：人工修正事件起点，留空则用候选 `start_ms`；
5. `human_split_points_ms` 可选：分号分隔切点，用于把一条候选拆成多条事件；
6. `human_split_types` 可选：拆分后各段类型不同时填写，用 `||` 分隔；
7. 判 `0` 时其余判定列可留空，建议在 `human_note` 写不计入原因；若只是并入其他事件，写 `subsumed_by=编号`；
8. 全部行都有判定后运行 `scripts/freeze_event_labels.py`。

`listen_start_s` / `listen_end_s` 是建议试听窗口（候选前 2 秒到候选后 5 秒），可用现有 `data/017_timeline_player.html` 或任意播放器定位。

## 批次 1（9 条）

| # | 优先级 | 时间 | 候选区间 | 片段 | 标记 | 原文（截断） |
| ---: | --- | ---: | --- | ---: | --- | --- |
| 1 | 普通 | 34.1s | 34120–41940 ms | 1 | candidate_boundary_unconfirmed | 那我们前面学的这四条运算定律当中，你发现有什么特点，区和？ |
| 2 | 普通 | 42.2s | 42160–47340 ms | 1 | candidate_boundary_unconfirmed | 比如说加法的交换律和结合律，他们都是什么？ |
| 3 | 高 | 93.3s | 93280–164320 ms | 2 | candidate_boundary_unconfirmed;long_candidate=71040ms;long_segment:8=60300ms;mixed_student_response_from_note:8;source_note_requires_review:8 | 那这样的两句话你还可以怎么说呢？比如说，第一句啊，我们小李是我和小张是我的好朋友。一句，我是你朋友，须爸爸爱我，妈妈也爱我，对我们可以分开，这是一种哦。好，那下一句，我还有那么我的好朋友是我是爸爸和妈妈爱我，我还有一种爸妈不爱我，爸爸妈都爱我啊，爸妈都爱我不就是第一种吗？爸爸和妈妈爱好吗？好，第二句话，第二句话，朱欣怡，你说想相对小李和小张都是都是我的好朋… |
| 4 | 普通 | 168.3s | 168340–183280 ms | 1 | candidate_boundary_unconfirmed | 25层括号四二十五乘括号4+2，是这样吗？好，王一翔，我问你，请问你的4+2算的是什么？每组的人数？ |
| 5 | 普通 | 199.2s | 199180–206660 ms | 1 | candidate_boundary_unconfirmed | 150人这样的题要很快口算出来，还有别的练算式方法吗？ |
| 6 | 普通 | 220.9s | 220900–224420 ms | 1 | candidate_boundary_unconfirmed | 那你25×4算的是什么？ |
| 7 | 普通 | 254.8s | 254840–268140 ms | 1 | candidate_boundary_unconfirmed | 25×2+25×4，好，朱雨辰，请问你25×2算的是什么？ |
| 8 | 普通 | 271.8s | 271820–284860 ms | 1 | candidate_boundary_unconfirmed | 一共有多少个人去抬水浇树？25个组嘛。一组两个人排水浇树，那就是有多少人在抬水和浇树。25×4算的是什么？ |
| 9 | 高 | 304.7s | 304660–325140 ms | 1 | candidate_boundary_unconfirmed;long_segment:29=20480ms | 我们用了两种不同的列综合算式的方法，最后的结果都是相同的150，而且也都是解决的同样的一个问题，就是一共有多少人参加了这次活动，那我们这两个算式是不是可以画等于号？ |

## 批次 2（8 条）

| # | 优先级 | 时间 | 候选区间 | 片段 | 标记 | 原文（截断） |
| ---: | --- | ---: | --- | ---: | --- | --- |
| 1 | 高 | 326.1s | 326060–331000 ms | 1 | candidate_boundary_unconfirmed;mixed_student_response_suspected:30=可以可以 | 可不可以？可以可以，那你来观察一下这两个算式。 |
| 2 | 普通 | 331.2s | 331200–334800 ms | 1 | candidate_boundary_unconfirmed | 用自己的话来总结一下，你发现了什么问题？ |
| 3 | 高 | 349.4s | 349440–371220 ms | 1 | candidate_boundary_unconfirmed;long_segment:34=21780ms | 加起来再加起来，好听懂他的意思吗？我面那个后面有点绕口是吧？那我们待会儿一起再来试一下。李子恒，你再来说一个数乘以两个数的和等于两个，这个数乘以分别数值乘以这两个数在。 |
| 4 | 高 | 392.1s | 392120–415600 ms | 1 | candidate_boundary_unconfirmed;long_segment:38=23480ms | 他说的对不对？我们一起来把他的话说一下。一个数乘两个数的和等于这个数分别乘这两个数再相加。这叫做乘法分配律。 |
| 5 | 高 | 432.7s | 432680–458980 ms | 1 | candidate_boundary_unconfirmed;long_segment:40=26300ms | 一个是不能乘两个数的，和等于这个数分别乘这两个数再相加，这叫做乘法分配率。好，那可以用字母表示吗？用字母表示啊，孙梦洁。 |
| 6 | 高 | 476.8s | 476840–508220 ms | 2 | candidate_boundary_unconfirmed;long_candidate=31380ms | 之陈均加C的额等于A×1×BA+A×1+A×C，好请坐，那如果我现在是变成中间这里会是减号怎么办呢？比如说。 \|\| A×B-C的和一个数乘两个数的差，那等于什么呢？ |
| 7 | 普通 | 559.4s | 559380–563540 ms | 1 | candidate_boundary_unconfirmed | 交换位置可以吧，怎么说？ |
| 8 | 普通 | 617.1s | 617100–624960 ms | 1 | candidate_boundary_unconfirmed | 你呢，根据左边的算式写出右边的算式吗？第一个。 |

## 批次 3（9 条）

| # | 优先级 | 时间 | 候选区间 | 片段 | 标记 | 原文（截断） |
| ---: | --- | ---: | --- | ---: | --- | --- |
| 1 | 高 | 667.1s | 667080–678700 ms | 1 | candidate_boundary_unconfirmed;source_note_requires_review:63 | 125×8+425×2+125×2好用，乘法分配率说一下。 |
| 2 | 普通 | 700.6s | 700580–709840 ms | 1 | candidate_boundary_unconfirmed | 下一题下面哪些算式是正确的第一题。 |
| 3 | 高 | 710.6s | 710620–722600 ms | 1 | candidate_boundary_unconfirmed;mixed_student_response_suspected:66=不对不对 | 第一题，严文俊，对还是不对？不对不对，好，正确的应该怎么写？正确的应该。 |
| 4 | 高 | 768.3s | 768300–769760 ms | 1 | candidate_boundary_unconfirmed;source_note_requires_review:73 | 对不对？ |
| 5 | 高 | 776.4s | 776400–801180 ms | 2 | candidate_boundary_unconfirmed;source_note_requires_review:75 | 等两个数的乘两个数的积可以吗？ \|\| 还是成本分配率吗？不是，所以这一题是对还是错，错错的看清楚这个符号，这里是乘，这里也是乘，这里应该运用我们什么。 |
| 6 | 普通 | 816.8s | 816760–819580 ms | 1 | candidate_boundary_unconfirmed | 对不对？ |
| 7 | 普通 | 849.6s | 849580–856400 ms | 1 | candidate_boundary_unconfirmed | 我们经常会列竖式，但是竖式中有没有我们今天学的乘法分配律？ |
| 8 | 普通 | 867.5s | 867500–871380 ms | 1 | candidate_boundary_unconfirmed | 在哪里存在的分配率？黄一中。 |
| 9 | 高 | 872.3s | 872300–894900 ms | 1 | candidate_boundary_unconfirmed;long_segment:84=22600ms | 我看到25就要考试的倍数，52÷4，等于你是用的那个口算简便方法了对不对？我的问题是在这个竖式当中，哪里有乘法分配律好再思考一下啊，周雨欣。 |

## 批次 4（8 条）

| # | 优先级 | 时间 | 候选区间 | 片段 | 标记 | 原文（截断） |
| ---: | --- | ---: | --- | ---: | --- | --- |
| 1 | 高 | 926.3s | 926320–971700 ms | 1 | candidate_boundary_unconfirmed;long_candidate=45380ms;long_segment:87=45380ms | 12的十位1去分别乘25，对不对？所以这个50是怎么来的价50是怎么来的？12×2对呀，它是2×25得来的。这个250是怎么来的？10×25得来的。所以我的25×12，我可不可以写成2×25+10×25可以吗？可以我们来算一下，对不对？就知道了。25×12，你列了竖式是300对吧？对。 |
| 2 | 高 | 972.3s | 972340–988280 ms | 1 | candidate_boundary_unconfirmed;mixed_student_response_suspected:88=是的， | 二乘25，50，十乘25，250，是不是300？是的，说明是对的。那为什么会对呢？2×25表示什么？表示。 |
| 3 | 高 | 1012.3s | 1012340–1063580 ms | 2 | candidate_boundary_unconfirmed;long_candidate=51240ms;long_segment:90=30100ms;long_segment:91=21140ms;mixed_student_response_suspected:91=没没有 | 记得下面哪些算式运用了乘法的确律，第一个第一个是第一个有没有用？有没有有我们把这句话来说一遍，一个数横每个数的等6个数分别乘这两个数再相家。所以第一题有运用。 \|\| 第二题有没有没没有有有，这一题跟我这一你的是一假吗？有没有有有为什么感觉变短了一点啊，你是不是后面还可以继续写，比如说你这个。 |
| 4 | 普通 | 1073.4s | 1073400–1078320 ms | 1 | candidate_boundary_unconfirmed | 是不是就等于这个数去乘它的和的等于多少吗？ |
| 5 | 高 | 1109.0s | 1109040–1121060 ms | 1 | candidate_boundary_unconfirmed;source_note_requires_review:98 | 怎么做运用今天所学啊一百九百九百八十六吧。 |
| 6 | 高 | 1121.3s | 1121260–1125480 ms | 1 | candidate_boundary_unconfirmed;source_note_requires_review:99 | 他这个题怎么做中心学的？ |
| 7 | 高 | 1126.3s | 1126300–1140700 ms | 1 | candidate_boundary_unconfirmed;mixed_student_response_suspected:100=嗯，我觉得 | 光闪蓝的数字，你觉得哪个可以变换一下？还有一本你会吗？嗯，我觉得就是986乘。 |
| 8 | 高 | 1144.6s | 1144620–1171000 ms | 1 | candidate_boundary_unconfirmed;long_segment:102=26380ms | 啊，从50和52米能口算出来结果吗？一耳床不能什么986×100+980，102跟整版有没有关系？什么关系？他很接近人脉是不是？那我可不可以把它变成100+2×100+2？怎么来的？ |

