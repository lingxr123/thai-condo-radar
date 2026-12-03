# 曼谷公寓雷达（Bangkok BTS Condo Radar）

监控曼谷 BTS 绿线 8 个车站（Siam / Chit Lom / Phloen Chit / Nana / Asok / Phrom Phong / Ratchathewi / Phaya Thai）2km 范围内的在售与在租公寓。

- 数据源：LivingInsider + DotProperty（公开挂牌页）
- 距离计算：OSM 出入口 + OSRM 步行路网（真实步行距离，非直线）
- 租金回报率：DotProperty/LivingInsider 租金 vs 售价中位

## 自动更新

GitHub Actions 每天北京时间 07:00（UTC 23:00）自动运行 `scripts/refresh.py` 全管线：
抓取 → 解析 → 步行距离 → 多源合并 → 租金聚合 → 生成地图 → 发布到 Pages。

网站：Pages 部署完成后见仓库 Pages 设置中的地址。

## 手动更新

Actions 页面 → update-condo-radar → Run workflow。

## 本地运行

```bash
python scripts/refresh.py           # 完整刷新（默认走本机代理，GOOGLE_PROXY 可覆盖）
python scripts/build_single.py      # 生成单文件离线版
```
