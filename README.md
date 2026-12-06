# 牵票 · 城际客运团体票口语改写

沿海客运的团体接线员每天要把乘客口中的“团体优惠”“别给我算学生团”“在荒原换乘”翻成售票条款。客服过去靠群公告确认新票规，遇到跨午夜班次还要翻两天时刻表。牵票记录词条的来电依据和签版，按起点、日期和人数解释口语，再根据当时的班次和团体配额报价。

## 启动

在工程目录使用 Python 3.11.2。服务和测试只用标准库。

```sh
python3 -m unittest
python3 -m app demo
python3 -m app seed
python3 -m app commands --role operator
python3 -m app call rewrite-journey --body '{"day":"2042-04-22","origin":"CEDAR","locale":"zh","passengers":12,"query":"团体优惠 从杉树总站 经荒原换乘站 到港湾站"}'
docker compose up --build --wait
```

本地临时服务可用 `python3 -m app api`。Docker 访问地址和覆盖方式见 [.env.example](.env.example)。接口是 JSON，登录后用 `POST /commands/操作名` 调用。示例账号是 viewer / viewer-demo、operator / operator-demo、admin / admin-demo。部署到来历可信的内网前，通过环境配置设置独立口令和签名密钥。

## 业务动作

| 人员 | 主要操作 |
|---|---|
| 订票查询 | 查看站点、查看在售票规、改写来电并生成报价 |
| 客服与调度 | 管理草稿词条、比对词典、调整同一路线的班次、预留及释放配额、登记候补并提交补位 |
| 票规负责人 | 登记站点、发布和退役票种、复核词条证据、签发在用词典 |

14:05，乘客报出 12 人去港湾站。用 `rewrite-journey` 查到要用的团体票、排除学生团，并注明经荒原换乘。客服用 `price-journey` 查班次和 42000 分报价，中转间隔不足的班次会被滤掉。通过 `hold-group-seats` 按报价预留。车次取消、票种退役、词典换版、报价过期或配额不足都会在预留前重新检查。完成或取消受理后，通过 `release-group-seats` 释放席位。

团体配额满了，用 `join-waitlist` 把来电挂在客人选定的班次上候补。有人退位后用 `recommend-waitlist` 按空位推荐能整团补上的候补：整团数最多优先，其次留下的乘客最少，顾不全时答复里写明取舍。柜台用 `promote-waitlist` 提交补位，事务内重查空位，两个柜台同时提交也不会把同一席许给两团；带幂等键重试不重复占座。词典换版后原话认出的票种变了，候补挂起等回电，确认后用 `restore-waitlist-entry` 恢复排队。

词典生效日期按发布事务变更。站点、票规和班次用半开日期区间。时刻以当地时间 UTC+08:00 表示，跨午夜时第二段班次查次日。票规、词典和班次均在预留凭据中留有版本记录。

- [词典审签](docs/dictionary-desk.md)
- [报价与占位](docs/fare-receipts.md)
- [团体候补](docs/waitlist.md)
- [HTTP](docs/http.md)
- [持久化](docs/persistence.md)
- [恢复](docs/recovery.md)
- [运行](docs/operating.md)
- [账号与权限](docs/roles.md)

`domain/` 为业务代码和 SQLite 迁移。虚构站点、时刻和来电示例位于 `fixtures/`。服务代码位于 `runtime/`。授权、HTTP、CLI、数据库备份、审计和超时清理均在本地运行。

MIT 许可，见 [LICENSE](LICENSE)。
