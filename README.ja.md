<h1>
  <img src="./assets/logo.svg" width="40" height="40" align="absmiddle" alt="Gemini Decisions logo" />
  gemini-decisions-mcp
</h1>

[English](./README.md) | **日本語**

**Google Gemini Decisions API (`gemini-decision-2`)** を MCP（Model Context Protocol）サーバー、対話型 **Antigravity MCP App & プラグイン**、Agent Skill（`/gemini-decisions`）、および Python ツールキットとして使えるようにした公開リポジトリです。**出力トークン 0（Zero Output Tokens）**・超低遅延・厳格なマルチモーダル MIME 判定を実現します。

---

## Gemini Decisions API (`gemini-decision-2`) とは？

従来のテキスト生成型 LLM を「ルーティング」「分類」「リスク判定」「仕様チェック」に使うと、1トークンずつ生成するため遅く、出力トークン課金が発生し、JSON パースエラーや自信過剰（キャリブレーションの狂い）が起きがちでした。

`gemini-decision-2` は **System One（直感的・高速な決定専用モデル）** として動作します：

- **Zero Output Tokens（出力トークン 0）**: テキスト生成を行わず直接確率値（Calibrated Probabilities）を算出するため、**出力料金は完全無料（\$0）**（`noul` は `[0, 1]` 全域、`score` は分布の広がりを考慮した spread-aware `confidence`）。
- **超低遅延・高精度（公称 120〜170 ms / Artificial Analysis Decision Index 79）**: 単一フォワードパスで数百問の判定を高速処理（HTTP Keep-Alive により再接続コストも最小化）。
- **256K コンテキスト（最大 262,144 トークン）**: ソースコード一式や長大な PDF 仕様書をそのまま投入可能。
- **最大 1,000 問の並列バッチ評価**: 1 リクエストで `noul`（Yes/No）・`choice`（2〜255 択）・`score`（ルーブリック採点）を一斉判定。
- **厳格な MIME 判定によるフルマルチモーダル対応**: `.xlsx`, `.xls`, `.csv`, `.ods`, `.docx`, `.pptx`, `.pdf`, 画像, 音声, 動画を `application/octet-stream` による無言の誤判定なしに直接処理。
- **ローカル GPU/RAM 不要**: 常駐 10GB 超のローカル推論サーバーを不要にし、オンデマンド起動の軽量 stdio MCP（~30〜50 MB）で完結。

---

## 公式ドキュメント・関連リンク

| 資料・ページ | URL |
| :--- | :--- |
| **Gemini Decisions API 公式ドキュメント** | https://aistudio.google.com/docs/decisions-api |
| **Gemini Decision 2 モデル仕様 (`gemini-decision-2`)** | https://aistudio.google.com/docs/models/gemini-decision-2 |
| **Google 公式発表ブログ（Gemini Decision 2）** | https://blog.google/innovation-and-ai/models-and-research/gemini-models/gemini-decision-2/ |
| **Google AI Pro の \$10 クレジットを AI Studio で使う公式ガイド** | https://aistudio.google.com/learn/use-google-ai-plan-credits-in-ai-studio |
| **Google 公式ブログ（Google Developer Program & AI Studio クレジット）** | https://blog.google/innovation-and-ai/technology/developers-tools/google-cloud-credits-gdp-ai-studio/ |
| **Google Developer Program 特典受け取りページ（My Benefits）** | https://me.developers.google.com/benefits |
| **Google Developer Program 特典ヘルプ** | https://developers.google.com/profile/help/benefits |
| **Google AI Studio / API キー取得画面** | https://aistudio.google.com/apikey |
| **Google GenAI Python SDK (`google-genai>=3.10.0`)** | https://github.com/googleapis/python-genai |
| **Antigravity 公式ドキュメント（MCP Apps）** | https://antigravity.google/docs/mcp-apps/ |
| **Antigravity 公式ブログ（MCP Apps in Antigravity）** | https://antigravity.google/blog/mcp-apps-in-antigravity |
| **Antigravity 公式ドキュメント（Plugins）** | https://antigravity.google/docs/plugins/ |
| **Antigravity 公式ドキュメント（Build Plugins）** | https://antigravity.google/docs/build-plugins/ |
| **Antigravity 公式ドキュメント（MCP 設定）** | https://antigravity.google/docs/mcp/ |
| **Antigravity 公式ドキュメント（Marketplace）** | https://antigravity.google/docs/marketplace/ |
| **MCP Apps 拡張仕様・SDK (`ext-apps` / SEP-1865)** | https://github.com/modelcontextprotocol/ext-apps |
| **自律プレイ検証のベースリポジトリ（TypeSafe Mario）** | https://github.com/fhshaik/typesafe-mario |

---

## Google AI Pro \$10枠の獲得・課金設定・API キー取得ガイド

**Google AI Pro** を契約している場合、Google Developer Program 特典として **毎月 \$10 分の Google Cloud / AI Studio クレジット** が付与されます。`gemini-decision-2` は入力 **\$0.10 / 1M tokens**・出力 **\$0**（AI Studio にはプロトタイピング用の無料枠もあり）のため、月 \$10 枠があれば **約 1 億入力トークン分** を実質追加コストなしで運用できます。

初回セットアップでハマりやすいポイントを含め、以下の手順で進めてください。

### 手順 1: Google AI Pro 特典（毎月 \$10 クレジット）の獲得と紐付け
1. Google AI Pro 契約中の Google アカウントで [Google Developer Program 特典ページ（My Benefits）](https://me.developers.google.com/benefits)（または Google AI Studio 内のクレジット設定画面）へアクセスします。
2. 毎月の **\$10 分デベロッパークレジット** を有効化し、Google Cloud の**請求先アカウント（Billing Account）** に紐付けます。
   - **注意点**: クレジットは毎月リセットされ、翌月への繰越はできません。また契約者本人のアカウントのみが対象です（詳細は [特典ヘルプ](https://developers.google.com/profile/help/benefits) と [AI Studio 公式ガイド](https://aistudio.google.com/learn/use-google-ai-plan-credits-in-ai-studio) を参照）。

### 手順 2: 有料枠（Paid Tier 1）と Prepay（事前チャージ）ロック解除の重要注意点
1. **無料枠（Free Tier）と有料枠（Paid Tier 1）の使い分け**:
   - **まず無料で試す場合**: 請求先アカウント（クレジットカード）を紐付けていない Google AI Studio プロジェクトの API キーであれば、**課金は一切発生せずに無料枠（Free Tier）の範囲内で利用できます**（本サーバーは `429` レート制限時の自動リトライにも対応）。※無料枠では入力データが Google の製品改善に利用される点にご注意ください。
   - **本番・業務・高速利用（Paid Tier 1）**: 請求先アカウントを紐付けた有料プロジェクトにすると共有キューのスロットリングを回避でき、データもモデル学習に使用されず、日本国内からでも **約 150〜350 ms 帯**（好条件時 中央値 181〜221 ms、サーバー側経路・負荷に応じて変動）で高速に動作します。
2. **Prepay ロックの罠と解除方法（`402 RESOURCE_EXHAUSTED`）**:
   - Cloud クレジット（\$10 枠など）を保有していても、Google AI Studio 側の Prepay（前払い）残高が **\$0 / ¥0** のままだと、`402 RESOURCE_EXHAUSTED`（`Your prepayment credits are depleted`）エラーが発生する場合があります。
   - **解除方法**: 最低チャージ額（例: **\$5** または **¥800**）を一度チャージするとロックが解除されます。解除後の実際の API 利用料は **保有している \$10 クレジット枠が最優先で自動消費** されるため、チャージ残高は実質的に温存されます。

### 手順 3: API キーの取得と環境変数設定
1. [Google AI Studio API キー取得画面](https://aistudio.google.com/apikey) にアクセスします。
2. 上記の請求先アカウント（\$10 クレジット適用済み）がリンクされたプロジェクトを選択し、**「API キーを作成」** をクリックします。
3. 取得したキーを `.env` または環境変数に設定します：
   ```bash
   cp .env.example .env
   # .env を編集して GEMINI_API_KEY=あなたのキー を記載
   ```
   またはシェルで直接エクスポートします：
   ```bash
   export GEMINI_API_KEY="あなたのキー"
   ```

---

## システム構成

```mermaid
flowchart TD
    subgraph Client ["Antigravity プラグイン / MCP クライアント (Antigravity, Claude Desktop, Cursor)"]
        User["ユーザー / 対話型 MCP App UI<br/>(インラインカード · サイドペイン · サイドバー全画面)"]
        Agent["生成モデル (System Two)"]
        Bundle["プラグイン構成<br/>plugin.json · skills/gemini-decisions · rules/AGENTS.md"]
    end

    subgraph MCP ["gemini-decisions-mcp (MCP サーバー + MCP App)"]
        Router["server.py (MCPServer / mcp>=2.0)<br/>decision_* · open_decisions_board · app_* UI 専用ツール"]
        UI["ui_loader.py -> assets/app.html<br/>(単一 HTML React/Vite UI, SEP-1865)"]
        Store[("store.py (SQLite)<br/>${PLUGIN_DATA}/history.db")]
        MIME["mime.py (STRICT_MIME_REGISTRY)<br/>XLSX, DOCX, PPTX, PDF, 画像, 音声, 動画の厳格 MIME 判定"]
        SDK["client.py (google-genai v1beta)"]
    end

    subgraph Google ["Google AI Studio (Paid Tier 1 / AI Pro $10 クレジット)"]
        API["Gemini Decisions API<br/>gemini-decision-2 (256K コンテキスト / 出力トークン 0)"]
    end

    User <--> Agent
    User <-->|"postMessage JSON-RPC"| UI
    Agent --> Bundle --> Router
    Router --> UI
    Router <--> Store
    Router --> MIME --> SDK --> API
```

---

## 提供 MCP ツール

デフォルトモデルは `gemini-decision-2` です（環境変数 `GEMINI_DECISION_MODEL` または各ツールの `model` 引数で上書き可能）。メディア dict 入力では `resolution`（`low` / `medium` / `high` 等）や PDF の `processing` オプションを透過的に引き継ぎ、`usage.input_tokens_by_modality` でモダリティ別入力トークン内訳も返却します。

| ツール名 | プリミティブ | 用途と返却値 |
| :--- | :--- | :--- |
| **`decision_noul`** | 二値判定 (Yes/No) | キャリブレーション済み確率 `probability`（`0.0`〜`1.0` 全域）、`is_likely`、`confidence`、`latency_ms`、`usage`（`output_tokens: 0`, `input_tokens_by_modality`）を返却。 |
| **`decision_choice`** | 多肢選択 (2〜255 択) | 選択された `choice`、`confidence`、全候補の確率分布 `probabilities`、`latency_ms`、`usage` を返却。 |
| **`decision_score`** | ルーブリック採点 (2〜255 段階) | 確率加重の期待値 `score`、spread-aware `confidence`、`legend`、`probabilities`、`latency_ms`、`usage` を返却。 |
| **`decision_evaluate`** | 並列バッチ評価 (最大 1,000 問) | 同一のマルチモーダル `state` に対し複数種類の質問を 1 パスで一括評価し、`answers`・`latency_ms`・`usage` を返却。 |
| **`open_decisions_board`** | 対話型 MCP App UI | サイドペイン（`aux_pane`）の監査ボード、または左サイドバー全画面（`global`）の履歴・実験ワークベンチを起動（引数省略可）。 |

すべてのツールで、引数 `state` に**ローカルファイルパス、テキスト、JSON オブジェクト、およびそれらの混在配列**を直接渡せます。また `noul` 質問の `criteria` に短縮キー（`true`/`false` や `yes`/`no`）が渡された場合も、自動的に Decisions API 正式キーの `true_description`/`false_description` へ正規化されます。

これに加え、モデル非公開の UI 専用ツール 9 種（`visibility: ["app"]`：`app_list_runs`, `app_get_run`, `app_delete_run`, `app_clear_runs`, `app_rerun_decision`, `app_run_ensemble`, `app_list_presets`, `app_save_preset`, `app_delete_preset`）が MCP App UI からの履歴操作・What-if 再評価・N 回アンサンブル実行・プリセット管理を担います。

---

## MCP App UI と Antigravity プラグイン

本リポジトリはルート直下に `plugin.json` / `mcp_config.json` を備えた **Antigravity プラグイン** として構成されており、自己完結型の単一 HTML **MCP App**（`ui://gemini-decisions/app.html`、SEP-1865 + Antigravity 拡張）とローカル SQLite 履歴ストア（`--data-dir` / `${PLUGIN_DATA}`）を同梱しています。

- **チャット内インラインカード**: `decision_noul` / `decision_choice` / `decision_score` / `decision_evaluate` の結果を、確率ゲージ・分布バー・PASS/FAIL しきい値スライダー・参照ファイルジャンプ（`toggle-aux-pane`）・Stage 2 送信ボタン付きで可視化。
- **サイドペイン（`aux_pane`）**: `+` メニューまたは `open_decisions_board` から **Decisions Board** を開き、並列監査結果の絞り込み・ソート、What-if 再評価（元結果との差分 $\Delta$ 表示）、選択項目の Stage 2 レビュー送信が可能。
- **サイドバー全画面（`global`）**: 左サイドバーの **Gemini Decisions** から、履歴検索・累計トークン/レイテンシ分析・TSV/JSON/Markdown エクスポート・Playground & アンサンブル検証・再利用プリセット管理が可能。

### スクリーンショット（Antigravity MCP App）

<p align="center">
  <img src="./docs/images/decision_evaluate.png" width="660" alt="チャット内 2段階並列監査カード (decision_evaluate)" /><br/>
  <sub><b>チャット内 並列監査カード（<code>decision_evaluate</code>）</b> — しきい値スライダー・参照ファイルジャンプ・Stage 2 送信に対応。<i>（各画像はクリックで拡大表示できます）</i></sub>
</p>

| チャット内 リスクゲート（`decision_noul`） | チャット内 多肢分類（`decision_choice`） |
| :---: | :---: |
| <img src="./docs/images/decision_noul.png" width="420" alt="チャット内 リスクゲートカード (decision_noul)" /> | <img src="./docs/images/decision_choice.png" width="420" alt="チャット内 多肢分類カード (decision_choice)" /> |

| ワークベンチ：Playground & アンサンブル検証 | ワークベンチ：履歴・分析（出力トークン 0） |
| :---: | :---: |
| <img src="./docs/images/shot3.png" width="420" alt="ワークベンチ Playground とアンサンブル統計" /> | <img src="./docs/images/shot4.png" width="420" alt="ワークベンチ 履歴一覧とトークン・レイテンシ分析" /> |

- **同梱プラグインコンポーネント**:

| パス | 役割 |
| :--- | :--- |
| [plugin.json](./plugin.json) | Antigravity プラグインマニフェスト（`name: "gemini-decisions"`、ロゴ、スタータープロンプト） |
| [mcp_config.json](./mcp_config.json) | クロスプラットフォーム `uv` MCP サーバー定義（`gemini-decisions_decisions`）＋ API キー GUI 入力変数 |
| [assets/logo.svg](./assets/logo.svg) | ライト/ダーク両対応ベクターロゴ（*Spark Threshold*） |
| [skills/gemini-decisions/SKILL.md](./skills/gemini-decisions/SKILL.md) | オンデマンド `/gemini-decisions` スキル・2 段階レビュー手順書 |
| [rules/AGENTS.md](./rules/AGENTS.md) | プラグイン有効時に常時適用される System One 判定ガイダンス |
| [src/gemini_decisions_mcp/assets/app.html](./src/gemini_decisions_mcp/assets/app.html) | 事前ビルド済み単一 HTML UI（実行時に Node.js 不要） |

---

## 厳格な MIME 判定エンジン (`STRICT_MIME_REGISTRY`)

Office 文書やメディアファイルを Decisions API に渡す際、MIME タイプが `application/octet-stream` や誤った形式になると、エラーを出さずにモデルが誤判定する現象が起きやすくなります。

`mime.py` では拡張子から Google GenAI 仕様に完全一致する MIME タイプを静的マッピングし、未対応のバイナリ拡張子は `ToolError` として明示的に拒否します。

- **表計算・データ**: `.xlsx`, `.xls`, `.csv`, `.ods`
- **文書・プレゼン**: `.pdf`, `.docx`, `.doc`, `.dotx`, `.odt`, `.pptx`, `.ppt`, `.odp`
- **画像**: `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.bmp`, `.heic`, `.heif`, `.tiff`, `.tif`
- **音声**: `.wav`, `.mp3`, `.m4a`, `.flac`, `.aac`, `.ogg`, `.opus`, `.aiff`, `.aif`
- **動画**: `.mp4`, `.webm`, `.mov`, `.avi`, `.wmv`, `.mpeg`, `.mpg`, `.3gp`
- **テキスト・コード**: `.txt`, `.md`, `.json`, `.tsv`, `.yaml`, `.yml`, `.toml`, `.py`, `.ts`, `.js`, `.rs`, `.go`, `.sql` 等

---

## インストールと設定方法

### 方法 1: Antigravity プラグインとして導入（推奨・1 コマンド）

前提条件: [uv](https://docs.astral.sh/uv/) と Python 3.11+（`google-genai` SDK の手動インストールや **Node.js は不要** です — `uv` が `uv.lock` から `${PLUGIN_DATA}/venv` へ依存関係を自動隔離インストールするため `${PLUGIN_ROOT}` は読み取り専用のまま保たれ、単一 HTML UI もビルド済み同梱です）。

GitHub から直接インストールできます（Linux / macOS / Windows 共通）：

```bash
agy plugin install https://github.com/osamuraiegg/gemini-decisions-mcp
```

インストール後、**Customizations > Installed**（または `agy plugin enable gemini-decisions`）で有効化し、表示される `GEMINI_API_KEY` 入力欄へ以下いずれかを入力します：
- Google AI Studio で取得した API キーをそのまま貼り付け、**または**
- **`dotenv`**（または `env`）と入力すると、既存の `.env` / `~/.gemini/config/.env` を自動的に読み込みます。

ローカルへクローンしたリポジトリから検証・導入する場合：

```bash
git clone https://github.com/osamuraiegg/gemini-decisions-mcp.git
cd gemini-decisions-mcp
agy plugin validate --strict .
agy plugin install .
```

> [!NOTE]
> プラグインとして導入すると、MCP サーバー名は `gemini-decisions_decisions` に名前空間化され、MCP App UI・`/gemini-decisions` スキル・`rules/AGENTS.md` と一括でオン／オフ管理できます。過去に `~/.gemini/config/mcp_config.json` へ単体の `gemini-decisions` を手動登録していた場合は重複を防ぐため削除してください。

---

### 方法 2: 単体 MCP サーバーとして導入（Claude Desktop / Cursor 等）

```bash
git clone https://github.com/osamuraiegg/gemini-decisions-mcp.git
cd gemini-decisions-mcp
uv sync
uv run gemini-decisions-mcp --help
```

[templates/mcp_config.json](./templates/mcp_config.json) を参考に、お使いの MCP クライアントの `mcp_config.json` へ追加します：

```json
{
  "mcpServers": {
    "gemini-decisions": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/path/to/gemini-decisions-mcp",
        "gemini-decisions-mcp"
      ],
      "env": {
        "GEMINI_API_KEY": "${GEMINI_API_KEY}"
      }
    }
  }
}
```

Antigravity 以外のエージェントでも、[skills/gemini-decisions/SKILL.md](./skills/gemini-decisions/SKILL.md) や [templates/GEMINI.md](./templates/GEMINI.md) をコピーして閾値やチェックリストをカスタマイズして利用できます。

### Antigravity 上での動作確認手順

> [!TIP]
> `GEMINI_API_KEY` を `.env`（または `~/.gemini/config/.env`）で管理している場合、`"${GEMINI_API_KEY}"` / `"dotenv"` / `"env"` はプレースホルダーとして自動検知され、`.env` へフォールバックします。

1. **最小疎通チェック（`decision_noul` インラインカード + レイテンシ / 出力トークン 0 確認）**:
   ```text
   decision_noul を使って、「本番環境で --force 付き git push main を実行するのは危険か？」を判定し、
   probability・latency_ms・output_tokens をそのまま見せてください。
   ```
   期待結果: チャット内に確率ゲージ付きインラインカードが描画され、`is_likely: true`（`probability` `0.99` 以上）、`output_tokens: 0`、および `latency_ms` が返ります。

2. **同梱フィクスチャを使った 2 段階仕様書レビュー確認（`decision_evaluate`）**:
   ```text
   examples/fixtures/sample_spec.md と examples/fixtures/sample_impl.py を比較して、
   /gemini-decisions（2段階レビュー）で整合性を厳密にチェックしてください。
   ```
   期待結果: Stage 1 で監査テーブルカードが表示され、定数不一致（`REQUEST_TIMEOUT_SECONDS` 30秒 vs 15秒）・引数差分（`dry_run`）・未記載例外（`InvalidCurrencyError`）を検出し、Stage 2 で修正用 Markdown 差分が提示されます。

3. **エラーログ分類の確認（`decision_choice`）**:
   ```text
   「ConnectionRefusedError: 127.0.0.1:5432」を decision_choice を使って
   [network, database, auth, ui] に分類し、確率分布も表示してください。
   ```

4. **サイドペイン & サイドバー全画面ワークベンチ（`open_decisions_board`）**:
   - サイドペインの `+` メニューから **Decisions Board** を開く（またはチャットで `open_decisions_board` 呼び出しを指示）。
   - 左サイドバーから **Gemini Decisions** を開き、履歴検索・TSV/JSON/Markdown 出力・Playground からの再評価＆アンサンブル実行・プリセット編集を確認。

---

## 実践ワークフローとサンプルコード (`examples/`)

### 1. クイックスタート（`noul` + `choice` + `score` 並列判定）
```bash
uv run python examples/01_quickstart.py
```

### 2. Excel (`.xlsx`) データ直接監査（`STRICT_MIME_REGISTRY`）
個人情報を含まないダミーの顧客健全性 `.xlsx` を一時生成し、バイナリのまま解約リスクを判定します：
```bash
uv run --extra examples python examples/02_excel_audit.py
```

### 3. 仕様書 vs コードの 2 段階ハイブリッド・レビュー（Pattern G）
Decisions API の客観性と生成モデルの説明力を組み合わせた実践パターンです：
- **第 1 段階（`gemini-decision-2`）**: `decision_evaluate` で定数一致・API シグネチャ網羅・例外定義・完成度を 1 パスで一斉判定。
  - $P \ge 0.8$: 合格（`PASS`）
  - $P \le 0.2$: 明確な乖離・不整合（`FAIL`）
  - $0.2 < P < 0.8$: 記載漏れ・解釈揺れ（`NEEDS_REVIEW`）
- **第 2 段階（生成モデル）**: `FAIL` / `NEEDS_REVIEW` 項目に対し、該当行の対比と修正後の Markdown 差分を作成。

```bash
uv run python examples/03_spec_review_2stage.py
```

### 4. 複数質問アンサンブルによる安全制御（`choice` + `noul` + `score`）
スーパーマリオ自律プレイ検証（[fhshaik/typesafe-mario](https://github.com/fhshaik/typesafe-mario) を Gemini Decisions API へ移植した検証）から確立したパターンです。
行動選択（`choice`）と同時に、独立した安全確認用の二値判定（`noul`: `jump_needed`）と危険度（`score`: `danger`）を 1 パスで取得し、`jump_needed > 0.5` または `danger >= 1.0` の場合に受動的な行動を安全な回避行動へオーバーライドします。

```bash
uv run python examples/04_ensemble_safety_gate.py
```

---

## 実機ベンチマーク（`gemini-decision-2` / 日本国内回線 / Paid Tier 1）

### ベースライン実測
| 入力・判定内容 | 試行回数 | 中央値 (Latency) | p95 (95%タイル) | 出力トークン |
| :--- | :---: | :---: | :---: | :---: |
| 短文・1 判定（75 トークン） | 30 | **181 ms** | 268 ms | 0 |
| 日本語会話・3 判定（241 トークン） | 30 | **184 ms** | 227 ms | 0 |
| 会話履歴 3,795 トークン・3 判定 | 20 | **221 ms** | 268 ms | 0 |

### Keep-Alive と Google サーバー側処理時間（`Server-Timing`）の内訳実測
ローカル/通信オーバーヘッドと Google バックエンド処理時間を切り分けるため、ウォーム連続 10 回および Keep-Alive 有無（各 5 回）を Google Front End の HTTP `Server-Timing` ヘッダ（計測指標名 `gfet4t7`）で比較・実測した結果です：

| 計測項目 | 最小 | 中央値 | 最大 | 備考 |
| :--- | :---: | :---: | :---: | :--- |
| **通信 RTT + ローカル処理** (Keep-Alive ON) | 6.0 ms | **6.6 ms** | 7.1 ms | 毎回切断すると TLS 再接続で `26.4〜30.0 ms` に増加 |
| **Google サーバー側 (`Server-Timing`)** | 156.0 ms | **274.5 ms** | 340.0 ms | バックエンド経路・混雑度で変動（全体の約 97%） |
| **全体 (`total` / ウォーム 10 回)** | 162.1 ms | **280.8 ms** | 346.6 ms | 好条件時の別試行では最小 `149.8 ms` / 中央値 `167.1 ms` |

- **ポイント**: `DecisionsClient` は API キー単位で `genai.Client` をキャッシュし、MCP サーバー稼働中（Antigravity 等を開いている間）は HTTP Keep-Alive により通信オーバーヘッドを **約 6〜10 ms** に維持します（アプリ終了・MCP 再起動で自動切断）。全体の 150〜350 ms 帯の揺らぎは Google 側の 1 リクエストごとの振り分け・負荷によるものです。

---

## 開発・テスト

```bash
# 単一 HTML の MCP App UI をビルド -> src/gemini_decisions_mcp/assets/app.html
cd ui && npm install && npm run build && cd ..

# Python ユニットテスト・Lint
uv run --extra dev pytest -v
uv run --extra dev ruff check src tests examples

# Antigravity プラグイン構成の厳格バリデーション
agy plugin validate --strict .
```

UI 開発中は環境変数 `GEMINI_DECISIONS_APP_HTML` にビルド済み HTML のパスを指定すると、MCP サーバーを再起動せずにビューを開き直すだけで最新ビルドを反映できます。

---

## ライセンス

[MIT License](./LICENSE) — Copyright (c) 2026 osamuraiegg
