# KCDT 美股趨勢溫度計

公開網站由 `.github/workflows/public-pages.yml` 喺全新目錄建置。TradingView 官方 widget 顯示行情；
BLS 提供 CPI 同非農資料；SEC 名冊提供公司搜尋。公開產物同個人 Journal 分開，Journal 沿用原有儲存方式。
供應商授權未核實期間，自訂收市策略暫停發布。舊 Cloudflare Worker 要另外部署新版，見 timer/README.md。
舊 history 分支、Git 歷史同以往下載嘅檔案未經清理。

## 舊版數據流程（只供維護參考，已退出公開發布）


每個交易日美股收市後，GitHub Actions 會：

1. 由 Wikipedia 拎 S&P 500 成份股名單
2. 由 Yahoo Finance 下載兩年日線（已調整拆股及派息）
3. 計市場溫度（8 個指標）、市場寬度、板塊強弱、強勢股
4. 生成 `site/index.html`，發佈到 GitHub Pages

更新時間（全部 GitHub Actions，時間係 UTC）：

- `daily.yml` 收市更新：21:50，後備 22:50／23:50／01:50／03:50（已經有當日收市就幾秒內停）。另外有 Claude 排程喺紐約 17:47 檢查，未有就手動觸發。只做價格同少量基本面，約 10 分鐘。
- `warm.yml` 中午基本面更新：17:40，後備 19:40。逐隻拎營收、EPS、行業、下次業績日，唔發佈，只存 cache 俾下次收市更新用。
- `premarket.yml` 盤前需知、`econ.yml` 經濟數據同新聞。
- `timer/`：Cloudflare 免費 Worker 做外部鬧鐘，準時叫 GitHub 開跑盤前同收市更新（GitHub 排程成日遲），設定睇 `timer/README.md`。

本地試行：

```
pip install -r requirements.txt
python -m kcdt          # 生成 site/index.html
python -m tests.test_build   # 唔使上網嘅測試
```

計法同門檻喺 `kcdt/compute.py`。只供數據及教育用途，唔構成投資建議。
