# Phase 0：資料集格式與基礎輸入輸出

> 完成提交：`2ce67d2`（Phase 0 Complete）
>
> 後續階段：[Phase1_Communication_Capture_ch.md](Phase1_Communication_Capture_ch.md)
>
> 完整格式規格：[Dataset_Format.md](Dataset_Format.md)

Phase 0 建立 OpenISAC Offline 的資料基礎：C++ 可以寫出資料集 v1 所需的
binary 與 NPY 檔案，Python 可以載入、驗證及查詢這些資料。此階段不啟動
BS、UE、ChannelSimulator，也不接入即時錄製掛接點。

## 1. 實作範圍

Phase 0 包含：

- 固定資料集 v1 的結構綱要、版本、檔名、資料型別、陣列形狀與軸順序。
- C++ little-endian binary writer。
- 不依賴 Python 的 C++ NumPy v1.0 writer。
- OpenISAC 內部 grid 與資料集標準 grid 的軸轉換。
- Python `DatasetLoader` 與可重現的 synthetic dataset。
- C++ 單元測試、Python 單元測試及 C++／Python 互通測試。

Phase 0 不包含：

- BS／UE 執行期錄製。
- Recorder 佇列、writer thread 或丟棄策略。
- 感知、距離－都卜勒、上行或 replay。

## 2. 系統結構

```mermaid
flowchart LR
    CPP["C++ 陣列／位元組"] --> BW["BinaryWriter"]
    CPP --> NW["NpyWriter"]
    BW --> DISK["資料集 v1 artifacts"]
    NW --> DISK
    SYN["Python synthetic dataset"] --> DISK
    DISK --> DL["DatasetLoader"]
    DL --> VAL["版本／型別／形狀／雜湊驗證"]
    DL --> ANA["NumPy 離線分析"]
```

### 2.1 主要檔案

| 路徑 | 責任 |
|---|---|
| `include/offline/BinaryWriter.hpp` | Binary writer 公開介面 |
| `src/offline/BinaryWriter.cpp` | 位元組、位元、整數、浮點數與複數 IQ 的 little-endian 寫入 |
| `include/offline/NpyWriter.hpp` | NumPy v1.0 writer 公開介面 |
| `src/offline/NpyWriter.cpp` | NPY header、資料型別、形狀、C-order 與 grid 軸轉換 |
| `offline/schema.py` | 資料集／frame schema、role、artifact 與資料型別常數 |
| `offline/DatasetLoader.py` | Manifest、index、frame、artifact 與設定檔雜湊驗證 |
| `offline/tests/synthetic_dataset.py` | 可重現的 BS／UE 測試資料 |
| `tests/offline_writer_tests.cpp` | C++ writer 單元測試 |
| `tests/offline_writer_fixture.cpp` | C++／Python 互通測試資料產生器 |
| `offline/tests/verify_cpp_writer_interop.py` | 使用 NumPy 與 `DatasetLoader` 驗證 C++ 輸出 |
| `offline/tests/test_dataset_contract.py` | 資料集格式契約測試 |
| `offline/tests/test_dataset_loader.py` | Loader、錯誤輸入及安全性測試 |

### 2.2 Binary 與 NPY 規則

`BinaryWriter` 支援：

- Raw bytes。
- 每個 byte 儲存一個 `0` 或 `1` 的 bit stream。
- Little-endian `int16`、`int32`、`float32`、`float64`。
- Complex64，以 `float32 I, float32 Q` 交錯儲存。

`NpyWriter` 支援 `uint8`、`int16`、`int32`、`float32`、`float64` 與
`complex64`。輸出固定為 NumPy v1.0、C-order，multi-byte 資料型別明確使用
little-endian。

OpenISAC C++ grid 的連續記憶體順序是：

```text
[ofdm_symbol][subcarrier]
```

資料集對外的標準形狀是：

```text
(subcarrier, ofdm_symbol)
```

`write_complex64_grid_symbol_major()` 會在寫檔時完成轉置。離線分析程式不可再次
交換這兩個軸。

### 2.3 Loader 驗證

`DatasetLoader` 會檢查：

- 資料集與 frame 的 major version。
- JSON／JSONL、index identity 與 artifact 路徑。
- NPY 的資料型別、形狀與軸資訊。
- Raw IQ 檔案大小及 I/Q 交錯格式。
- Bit artifact 是否只包含 `0`、`1`。
- YAML snapshot 的 SHA-256。
- 重複 frame、路徑穿越與截斷檔案。
- `.partial.*` 未完成 frame；這類目錄會被忽略。
- Capture index 缺口及 recorder event。

## 3. 測試環境

所有命令都必須在 repository root 執行。VMware 中的範例位置是：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
pwd
ls
```

`ls` 至少應看到：

```text
CMakeLists.txt  offline  include  src  tests  docs
```

Phase 0 core-only 測試不需要 UHD、AFF3CT、FFTW、ZeroMQ 或 yaml-cpp。最低需求：

- CMake 3.18 以上。
- 支援 C++17 的編譯器。
- Python 3.10 以上。
- NumPy。

建議使用虛擬環境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install numpy
```

若 `python3 -m venv` 不可用：

```bash
sudo apt update
sudo apt install python3-venv
```

每次開啟新終端機後，需重新執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
source .venv/bin/activate
```

## 4. Python 測試

執行：

```bash
python3 -B -m unittest \
  offline.tests.test_dataset_contract \
  offline.tests.test_dataset_loader
```

目前共有 42 項測試，分成下列兩組。

### 4.1 資料集格式契約

`offline.tests.test_dataset_contract` 驗證：

| 測試內容 | 測試原因 |
|---|---|
| 資料集與 frame schema／版本 | 避免 writer 與 loader 使用不同格式 |
| Grid 軸順序 | 防止 subcarrier 與 OFDM symbol 對調 |
| 標準 role 名稱 | 確保 BS、UE、感知角色命名一致 |
| BS／UE synthetic dataset tree | 確認 manifest、index、nodes、roles、frames 結構 |
| JSON／JSONL | 防止 manifest 或 index 無法解析 |
| TX／RX grid | 驗證 `<c8`、shape、stage 與數值 |
| Raw IQ | 驗證 little-endian 與 `I,Q,I,Q...` 排列 |
| Bits、QPSK index、resource map | 確保 BER／SER ground truth 可用 |
| Channel anchor 與 LLR | 確認通道矩陣、symbol index 與 soft information 對應 |
| YAML snapshot 與 SHA-256 | 確保實驗設定可重現且未遭修改 |
| Frame 名稱與 `.partial` | 防止讀取未完成的 frame |
| 固定亂數種子 | 相同輸入必須產生相同測試資料 |

### 4.2 DatasetLoader

`offline.tests.test_dataset_loader` 驗證：

| 測試內容 | 測試原因 |
|---|---|
| 載入 BS／UE synthetic dataset | 合法資料必須能正常開啟 |
| 列出 nodes、roles、frames | 離線分析必須能查詢資料 |
| `get_frame()` | 可依 node、role、capture index 精確取得 frame |
| NPY memory mapping | 大型陣列不必全部載入記憶體 |
| Raw IQ 還原 | Binary IQ 必須正確還原為 complex64 |
| Optional／required artifact | 缺少非必要資料與必要資料時要有不同處理 |
| Major／minor version | 拒絕不相容版本，允許較新 minor 並提出警告 |
| 重複 identity 與路徑穿越 | 防止錯誤索引及資料集外檔案存取 |
| 截斷 IQ、非法 bit、NPY 不一致 | 損壞資料不可被當成有效資料 |
| Config SHA-256 | 偵測錄製後被修改的設定 |
| Capture gap 與 event | 能找出遺失 frame 與 recorder drop |

成功時最後顯示：

```text
Ran 42 tests in ...s

OK
```

若出現 `ModuleNotFoundError: No module named 'numpy'`，代表執行測試的 Python
環境沒有 NumPy；先啟用虛擬環境並安裝 NumPy。

## 5. C++ Writer 與跨語言互通測試

```bash
cmake -S . -B build-phase0 \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase0 --parallel

ctest --test-dir build-phase0 \
  --output-on-failure \
  -R '^OfflineWriter(CppUnit|PythonInterop)$'
```

`OfflineWriterCppUnit` 檢查：

- Little-endian 實際 byte order。
- NPY header、資料型別與形狀。
- Complex64 IQ 格式。
- Grid 軸轉換。
- 非法 bits、null pointer、shape 不符及拒絕覆寫。

`OfflineWriterPythonInterop` 由 C++ 寫檔，再用 NumPy 與 `DatasetLoader` 讀回，
逐項比較資料型別、形狀、軸順序及數值。

在 Phase 0 完成提交 `2ce67d2` 中，完整 CTest 預期為 `2/2`。目前 `main` 已加入
後續階段，不加 `-R` 時測試數量會更多。

## 6. 成功定義

Phase 0 必須同時符合：

1. Python 的 42 項測試顯示 `OK`。
2. `OfflineWriterCppUnit` 為 `Passed`。
3. `OfflineWriterPythonInterop` 為 `Passed`。
4. CMake configure 與 build 的 exit code 都是 `0`。
5. 測試沒有在 repository 的 `capture/` 留下 fixture。

Phase 0 的目的不只是「檔案可以開啟」，而是證明資料型別、byte order、形狀、
軸順序、metadata 與實際內容完全一致，損壞資料也能被攔截。
