# KCDT 獨立 Access 測試站

呢個 Worker 只供測試。合併 PR 唔會自動建立 Worker、修改 DNS、邀請朋友或關閉 GitHub Pages。正式站繼續公開，原本個連結仍然用到。

測試站通過 [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/) 登入，再由 Worker 核對 [Access 簽署嘅登入憑證](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/) 同完整電郵。每次讀頁面、JSON、圖表、報價同檢查報告都經過呢兩關。測試站只讀取正式站已發布嘅檔案，同埋現有 timer 嘅延遲報價。佢冇權限觸發更新。瀏覽器收到私人、唔快取嘅回應。

## 先喺本機測試

喺專案根目錄開 PowerShell，使用 Node.js 22 或以上，依次執行以下指令。第一行安裝測試用依賴，第二行用本機產生嘅臨時憑證試登入規則。第三行測網站資料同帳戶隔離。全部都唔會部署。

```powershell
npm.cmd --prefix access ci --ignore-scripts
npm.cmd --prefix access test
node tests/test_access_data.mjs
```

## 第四階段 · 單獨啟用前嘅設定

要等站主確認測試子域名同部署時間。唔好用正使用中嘅域名、GitHub Pages 或計時器嘅地址做試驗。預留一個未用過嘅子域名，例如 `preview.example.com`。以下步驟只適用於已由 Cloudflare 管理嘅域名。

1. 喺 Cloudflare Dashboard 入 Zero Trust → Access controls → Applications。新增 Self-hosted 應用，保護整個測試主機，包括所有路徑。用 [One-time PIN](https://developers.cloudflare.com/cloudflare-one/integrations/identity-providers/one-time-pin/) 或已設定嘅登入方式。設定 [Allow 規則](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/)，Include → Emails 初期只填站主一個完整電郵。核對冇 Everyone、整個電郵域名、Bypass 或較具體路徑嘅放行政策。
2. 記低 Zero Trust team domain 同應用嘅 Audience 標籤（AUD）。將 `access/wrangler.example.jsonc` 另存為同目錄嘅 `wrangler.jsonc`。將兩處主機名換成實際測試子域名，填好 TEAM_DOMAIN 同 ACCESS_AUD。TEAM_DOMAIN 只填例如 `team.cloudflareaccess.com`，唔好加協定或斜線。保留 workers_dev 同 preview_urls 為 false。測試站使用[獨立自訂域名](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/)。
3. 只部署 `access` 目錄嘅 Worker，唔好覆蓋 `kcdt-timer`。首次部署未有白名單會拒絕所有人。喺新 Worker 嘅 Settings → Variables and Secrets 新增 Secret `ALLOWED_EMAILS`，填站主完整電郵。日後如要加人，先取得同意，再喺兩邊白名單加相同電郵，Worker 多個電郵用英文逗號分隔。唔好將電郵、密碼、登入碼、Token、交易備份或實際配置提交到 GitHub。
4. 用無痕視窗試首頁、`/data.json`、`/h/index.json`、`/pm/index.json`、`/quotes?s=NVDA` 同 `/_check`。未登入應先見到 Access 登入頁，未獲准帳戶應被拒絕，站主登入後先可以讀。未合併對應網站程式或首頁識別標記唔匹配時，測試站首頁會回 503。
5. 喺 [Access authentication logs](https://developers.cloudflare.com/cloudflare-one/insights/logs/dashboard-logs/access-authentication-logs/) 選測試應用，核對登入時間、身份及允許或拒絕結果。呢啲係登入紀錄，唔會記錄逐個頁面嘅操作。Worker 冇另外記錄帳戶、憑證、選股或交易內容。移除使用者時兩邊白名單都要改，並撤銷舊 session。

## 第五階段 · 正式切換前逐項驗證

| 項目 | 需要見到嘅結果 |
|---|---|
| 自動更新 | 分別喺盤前、盤中同收市流程完成後睇 `/_check`。matching 應為 true，close、brief、version 內時間亦要同已完成嘅 GitHub Actions 對上。matching 只代表檔案一致，舊快照都可以一致。 |
| 缺資料 | 對照正式站及測試站嘅歷史日期、待核實事件、延遲價時間同 NQ 缺線。舊快照保持原有缺口，唔好事後重建當時未知嘅數字。 |
| Gmail | 另行確認後，喺 Firebase Authentication 加入測試站嘅 Authorized domain。Access 同 Firebase 係兩個登入步驟。用原本帳戶喺測試站登入，核對 Journal、Watchlist、篩選條件、Playbook 同圖片。測試站只從伺服器讀取，唔會搬資料或寫入雲端。重載後要再登入 Firebase。實際 Firestore 存取權仍由伺服器規則控制。 |
| 個人資料 | 不同域名唔共用瀏覽器儲存。保留舊站同本機備份，核對交易筆數、盈虧、備註、清單、策略、截圖同設定。先用獨立測試帳戶驗證重複匯入同帳戶隔離。私人資料唔可以擺入公開 repo 或 GitHub Actions log。 |
| 阻止分享 | 依家仍然依賴公開 Pages，所以 `cutoverReady` 固定係 false。正式切換要先改為私有來源，處理公開 history 分支、舊 Pages、部署快取、公開報價路徑、測試網址及現有下載副本嘅限制。同步調整讀取正式快照嘅更新流程，再由未登入視窗複驗。 |

未完成以上驗證前保留正式站同原有排程。停用測試時先以 Access 封鎖測試應用，確認無人可讀後再由站主決定後續。唔好先解除登入保護。
