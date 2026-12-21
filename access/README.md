# KCDT 私人站發佈及回復

合併時會用現有快照更新原站程式。唔會改 DNS、Cloudflare Access、Firebase 規則、收費計劃、timer 或排程。GitHub Pages 仍公開。新 Worker 要連埋網站檔案一齊發佈，唔好單獨貼 worker.mjs 去 Dashboard，亦唔好再貼舊版鏡像程式。

## 1 · 先驗證現有 Access

- 喺 Cloudflare → Workers & Pages → kcdt-access-preview 檢查 Access 保護 **All traffic**，包括固定 workers.dev 網址。關閉額外 Preview URLs 或逐個確認受保護。唔改 kcdt-timer。
- 喺 Zero Trust → Access controls → Applications 核對應用覆蓋整個主機。Allow 只填獲准嘅完整電郵，唔用 Everyone、Bypass 或全域名。用無痕視窗測試未登入同非白名單帳戶，再睇 [Access authentication logs](https://developers.cloudflare.com/cloudflare-one/insights/logs/dashboard-logs/access-authentication-logs/)。移除使用者時要更新兩邊白名單同撤銷 session。
- Worker Production 需要 PREVIEW_HOST、TEAM_DOMAIN、ACCESS_AUD 同 ALLOWED_EMAILS。ALLOWED_EMAILS 用 Secret，多個電郵用英文逗號隔開。KCDT_QUOTES 綁定現有 kcdt-timer，唔需要佢嘅 GitHub 權限。先記低可回復嘅 Worker 版本。
- Firebase Authentication → Settings → Authorized domains 只新增指定私人主機，保留原有域名。Access 管網站入場，Google 登入用於存取自己嘅雲端紀錄。Firestore 安全規則仍要獨立核對 UID。

## 2 · 離線驗證

喺專案根目錄開 PowerShell，裝好 requirements.txt、pytest 同 Node.js 24 後執行以下指令。最後兩項需要同版本嘅完整 site 目錄。開 PR 嘅測試會喺 GitHub runner 讀現有快照重建，唔會上載 Worker。

```powershell
npm.cmd --prefix access install --ignore-scripts
python -m pytest -q tests
node --test access/preview.test.mjs tests/test*.mjs
python -m access.release check
.\access\node_modules\.bin\wrangler.cmd versions upload --config access/wrangler.private.json --keep-vars --dry-run
```

## 3 · 並行測試

1. 用 [個別 Worker 權限](https://developers.cloudflare.com/workers/authorization/workers/) 建立只限 kcdt-access-preview 嘅 Editor token。如介面唔支援指定 Worker，先停低，唔好擴闊到全帳戶。喺 GitHub repo → Settings → Secrets and variables → Actions → Secrets 新增 CLOUDFLARE_ACCOUNT_ID 同 CLOUDFLARE_API_TOKEN。唔好貼入程式、PR、紀錄或對話。
2. 完成以上核對同合併後，喺同一頁 Variables 加 KCDT_DELIVERY，值填 shadow。KCDT_SYNC 初期留空。去 Actions → Verify private site alongside Pages → Run workflow，揀 main。呢步會更新獨立測試 Worker，原站繼續照常發佈。
3. 每次原站成功，工作流程會核對 main 最新快照、原站已發佈資料同檔案。候選版本保留現有設定，檢查登入、報價同靜態檔案綁定，再核對冇其他部署搶先改動先啟用。備用排程無新快照會跳過。任何失敗要睇 log，唔好淨係睇綠剔。
4. 登入後睇 /_check，應見 publicOrigin=false、quotesBound=true、matching=true、sync=false。桌面同手機分別測試網站全部分頁、/data.json、/s/NVDA.json、/h/index.json、/pm/index.json 同 /quotes?s=NVDA。重開無痕視窗，未登入唔應讀到任何內容。核對實際報價時間、盤後標示同原站，保留來源缺值提示。

## 4 · 核對私人紀錄同更新

- 原站先保留本機同雲端備份，唔好將備份放入 repo、Actions 或 Worker。新舊域名嘅瀏覽器資料獨立。舊私人測試站如果有未登入 Gmail 時儲存嘅本機紀錄，更新前先匯出。新版按 Access 身份分開本機紀錄，唔會將未標明擁有人嘅舊資料自動分配畀登入者，亦唔會刪除或搬移原有資料。原帳戶登入後逐項核對 Journal 筆數、盈虧、備註、Watchlist、篩選設定、Playbook 同截圖。
- 私人裝置首次過 Cloudflare Access 後，用相同電郵登入 Google。舊鏡像會由同一網站嘅 [Access 身份端點](https://developers.cloudflare.com/cloudflare-one/access-controls/policies/external-evaluation/) 核對電郵。新 Worker 會直接提供核對值。兩種方式都由 [Firebase SDK](https://firebase.google.com/docs/auth/web/auth-state-persistence) 記住登入，唔影響原站或改變雲端讀寫權限。
- 試重新整理、關閉再開瀏覽器、切換 Access 帳戶同主動登出。正常應自動恢復同一人嘅登入，其他電郵唔應見到上一位嘅紀錄。網站登出會清除 Firebase 登入狀態，Access 仍然有獨立時限。無痕模式、封鎖瀏覽器儲存、清除網站資料或 Google 撤銷登入後可能要再登入。共用電腦應用獨立瀏覽器設定檔，離開前登出兩邊。
- 要真實試寫，先準備一個獲准嘅獨立空白測試帳戶。喺測試 Worker 新增 Secret SYNC_TEST_EMAIL，填測試電郵。兩邊白名單加入同一測試電郵。GitHub Variables 加 KCDT_SYNC=test，再手動跑並行測試。只准設定嘅測試帳戶喺 Access 同已驗證 Google 電郵相符時試寫。用測試內容試新增、修改、重載後再登入、第二部裝置讀取同帳戶隔離。唔好改原有紀錄。測試後改返 readonly 再發佈，核對 /_check。呢個寫入開關只控制網站客戶端，伺服器授權由 Firestore rules 負責。
- 最少核對一輪真正有發佈嘅 Pre-market brief、Intraday econ refresh、Daily update 同盤中基本面快取。比較 Action 完成時間、/_check 嘅 brief、close、version 同網站顯示，確認重載同已打開嘅分頁都收到更新。matching 只代表檔案一致，唔保證最新。cutoverReady 固定為 false，避免自動批准切換。

## 5 · 正式切換同回復

- 以下步驟只供完成核對之後。先確認私人 repo 嘅 Actions 額度、外部 timer 權限、快取保留、history 分支同私人備份。Workflows 仍需要可還原嘅最新 site 快取。如快取失效先停低，保留現有 Worker 版本，切勿用空白內容覆蓋。處理既有公開副本、公開報價端點同下載檔案嘅限制。
- 暫停並行發佈前等現有任務完成。確認切換窗口後，KCDT_DELIVERY 改為 private，配合 repo 轉為 private 同停用 Pages。私人模式發佈要求兩個條件同時成立。從 main 跑 Publish website from saved data，核對登入、資料版本同報價。最後核准先將 KCDT_SYNC 改成 enabled 再發佈。唔好自行移除原域名，保留未搬移本機資料嘅回復方法。
- 用未登入視窗複驗原網址、JSON、history、舊 Worker 版本 URL 同私人站，檢查未授權讀取。獨立 Access 唔能夠收回已下載嘅公開資料。
- 並行測試有問題，清空 KCDT_DELIVERY、等發佈停止，再去 Workers & Pages → kcdt-access-preview → Deployments 揀返之前驗證過嘅版本。正式切換後只回復可獨立運行嘅私人版本。舊鏡像依賴 Pages，唔適合用嚟回復私人站。唔重新公開 repo，唔用舊備份蓋過新雲端資料。
