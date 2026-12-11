# FTB Quests 繁體中文翻譯工具

適用於 Minecraft **1.21.1 / NeoForge** 上使用 SNBT 語系檔的 FTB Quests 整合包。讀取英文任務書，以 OpenAI Responses API 批次翻譯成台灣繁體中文，驗證後輸出可分享的漢化 ZIP。

## 1. 準備來源與 API 金鑰

需要 Python 3.10 以上。解壓專案後，在含有此 README 的資料夾開啟 PowerShell。CLI 可直接從原始碼執行，使用 Python 標準函式庫。

在 CurseForge 整合包的選單使用「開啟資料夾」，取得實例路徑。工具接受下列來源。

| 來源 | 讀取方式 |
| --- | --- |
| CurseForge 實例資料夾 | 在 `config/ftbquests/quests/lang/` 尋找英文語系 |
| CurseForge 匯出的 ZIP | 讀取 `overrides/config/ftbquests/quests/lang/`，也接受 ZIP 根目錄下的 `config/` 版型 |
| `lang/` 資料夾或 `en_us.snbt` | 直接讀取英文語系 |
| `lang/en_us/` 資料夾 | 遞迴合併 Lang Splitter 的 `.snbt` 分檔 |

同時有 `en_us.snbt` 和 `en_us/` 時，實例或匯出 ZIP 優先讀取單檔。要使用尚未合併的分檔，直接傳入 `lang/en_us/`。若只有 `.snbt_merged`，請使用 Lang Splitter 合併產生的 `en_us.snbt`。若是從舊版移轉且無英文語系檔，先使用整合包對應版本啟動遊戲並載入任務書，再檢查是否產生語系檔。此工具處理語系檔中的文字。 [FTB Quests 版本紀錄](https://github.com/FTBTeam/FTB-Quests/blob/main/CHANGELOG.md) · [All The Mods 翻譯指南](https://allthemods.github.io/alltheguides/guides/translations/) · [Lang Splitter](https://www.curseforge.com/minecraft/mc-mods/ftb-quests-lang-splitter)

```powershell
Copy-Item .env.example .env
notepad .env
```

把 OpenAI API 專案金鑰填入 `OPENAI_API_KEY`。預設模型為 `gpt-4.1-mini`，可用 `OPENAI_MODEL` 或 `--model` 改成你的 API 專案可使用、支援 Structured Outputs 的模型。現有環境變數優先於 `.env`，`--model` 優先於兩者。翻譯會傳送待翻的任務文字、語系鍵及相符術語至 OpenAI API，並按 API 用量計費。只分享輸出的漢化 ZIP，妥善保管 `.env`。 [OpenAI API 快速入門](https://developers.openai.com/api/docs/quickstart) · [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [GPT‑4.1 mini](https://developers.openai.com/api/docs/models/gpt-4.1-mini)

## 2. 掃描、翻譯與打包

將下面的 `$pack` 改成 CurseForge 實例或匯出 ZIP 路徑。

```powershell
$pack = 'C:\Path\To\Your CurseForge Pack'
python -m ftb_quest_zh inspect "$pack"
python -m ftb_quest_zh translate "$pack" --glossary glossary.json --out build/zh_tw.snbt
python -m ftb_quest_zh validate "$pack" build/zh_tw.snbt
python -m ftb_quest_zh package build/zh_tw.snbt --source "$pack" --out build/ftb-quests-zh_tw.zip
```

- `glossary.json` 將英文術語對應到指定譯名。工具會把命中的術語連同該批文字傳給模型，可在封裝前人工校對譯文。
- 翻譯時會保護 Minecraft 色碼、FTB 分頁和圖片標記、佔位符（如 `%1$s`、`{player}`）、命名空間 ID、網址與換行。斜線指令在獨立一行、由色碼包住，或置於反引號內時也會受到保護。原始 JSON 文字元件與其中的點擊事件保留原文。含有模組專用標記時，請檢查 `ftb_quest_zh/protection.py` 的規則及遊戲中的顯示結果。
- 每一批通過檢查後寫入本機 SQLite 快取。中途失敗可執行同一指令續跑。若某一批持續回傳破損的佔位符，可用 `--batch-size 1` 縮小範圍並從錯誤中的語系鍵定位。
- 已審閱的試譯可以指定 `--approved-source 英文試譯.snbt --approved-target 繁中試譯.snbt`。工具會先核對試譯英文與整包來源的語系鍵、原文和清單。翻譯時直接沿用譯文；給 `validate` 和 `package` 加上同一組參數，也會核對輸出中的這些譯文。
- `validate` 和 `package` 會比對語系鍵、清單結構、非文字值及受保護標記。檔案已存在時，使用 `--force` 明確允許取代。
- 選擇性安裝 CLI 可執行 `python -m pip install .`，安裝後可使用 `ftb-quest-zh` 指令。

## 3. 分享與安裝

`build/ftb-quests-zh_tw.zip` 裡只有 `config/ftbquests/quests/lang/zh_tw.snbt`。請和收件者確認適用的整合包與版本。

1. 關閉 Minecraft。從 CurseForge 開啟對應實例資料夾。
2. 若已有 `zh_tw.snbt`，先備份，再將漢化 ZIP 的 `config` 解壓到實例根目錄，與現有的 `config` 合併。
3. 重新啟動遊戲，把語言設成「繁體中文（台灣）」，打開任務書檢查章節、任務描述、分頁及連結。多人伺服器應請管理員把同一語系檔放到伺服器的對應路徑並重新載入。
4. 若要分享能由 CurseForge 的「匯入」功能安裝的完整整合包，先把語系檔放進實例，再用 CurseForge 匯出該實例並包含相應的設定檔。完整整合包 ZIP 會包含 CurseForge 的 `manifest.json` 和 `overrides/`。 [CurseForge 匯出說明](https://support.curseforge.com/support/solutions/articles/9000197908-exporting-a-modpack-for-curseforge-project-submission)

## 4. 離線驗證

範例是專案自帶的任務語系與手寫譯文，可在設定金鑰前測試。單元測試會模擬 OpenAI HTTP 回應。

```powershell
python -m unittest discover -s tests -v
python -m ftb_quest_zh inspect examples/en_us.snbt
python -m ftb_quest_zh package examples/zh_tw.snbt --source examples/en_us.snbt --out build/demo-zh_tw.zip
python -m zipfile -l build/demo-zh_tw.zip
```

## 專案架構

| 路徑 | 用途 |
| --- | --- |
| `ftb_quest_zh/snbt.py` | 解析 FTB SNBT，按字串位置修改文字並保留其餘格式 |
| `ftb_quest_zh/protection.py` | 暫代、還原並檢查格式碼、參照和佔位符 |
| `ftb_quest_zh/openai_api.py` | Responses API、結構化輸出和暫時性錯誤重試 |
| `ftb_quest_zh/translate.py` | 術語選取、批次翻譯及 SQLite 快取 |
| `ftb_quest_zh/pack.py` | 讀取整合包來源、驗證對照與產生漢化 ZIP |
| `ftb_quest_zh/cli.py` | `inspect`、`translate`、`validate`、`package` |
| `tests/`、`examples/` | 離線測試、英文範例及手寫繁中樣本 |
| `.env.example`、`glossary.json`、`pyproject.toml` | API 設定範本、術語表和專案設定 |

