# Phase 0：Dataset v1 與基礎 I/O

> 完成提交：`2ce67d2`（Phase 0 Complete）
> 前置規格：[Offline_Analysis_Framework_Specification.md](Offline_Analysis_Framework_Specification.md)
> Dataset 規格：[Dataset_Format.md](Dataset_Format.md)

Phase 0 建立 OpenISAC Offline 的資料格式基礎：C++ 可以不依賴 Python 或第三方
NPY 函式庫寫出 Dataset v1 所需的 binary／NPY 檔案，Python 則可載入、驗證及查詢
資料集。此階段沒有接入 BS、UE 或 sensing 的 realtime hook。

## 1. 範圍

Phase 0 包含：

- 固定 Dataset v1 的 schema、檔名、dtype、shape 與 axis 規則。
- C++ little-endian binary writer。
- C++ NumPy v1.0 writer。
- OpenISAC 內部 grid 與 Dataset canonical grid 的軸轉換。
- Python `DatasetLoader`、synthetic dataset 與格式驗證。
- C++ writer、Python loader 及跨語言互通測試。

Phase 0 不包含：

- BS／UE runtime 錄製。
- recorder queue、writer thread 或 drop policy。
- sensing、Range-Doppler、uplink 或 replay。

## 2. 結構

```mermaid
flowchart LR
    CPP["C++ array / bytes"] --> BW["BinaryWriter"]
    CPP --> NW["NpyWriter"]
    BW --> DISK["Dataset v1 artifacts"]
    NW --> DISK
    SYN["Python synthetic dataset"] --> DISK
    DISK --> DL["DatasetLoader"]
    DL --> VAL["Schema / dtype / shape / hash validation"]
    DL --> ANA["NumPy / offline analysis"]
```

### 2.1 主要檔案

| 路徑 | 責任 |
|---|---|
| `include/offline/BinaryWriter.hpp` | binary writer 公開介面 |
| `src/offline/BinaryWriter.cpp` | bytes、bits、整數、浮點與 interleaved IQ 的 little-endian 寫入 |
| `include/offline/NpyWriter.hpp` | NumPy v1.0 writer 公開介面 |
| `src/offline/NpyWriter.cpp` | NPY header、dtype、shape、C-order 與 grid 軸轉換 |
| `offline/schema.py` | Dataset／frame schema、role、artifact 與 dtype 常數 |
| `offline/DatasetLoader.py` | manifest、index、frame、artifact 與 config hash 的載入和驗證 |
| `offline/tests/synthetic_dataset.py` | 可重現的 BS／UE synthetic dataset fixture |
| `tests/offline_writer_tests.cpp` | C++ writer 單元測試 |
| `tests/offline_writer_fixture.cpp` | 產生跨語言測試資料 |
| `offline/tests/verify_cpp_writer_interop.py` | 用 NumPy 與 `DatasetLoader` 驗證 C++ 輸出 |
| `offline/tests/test_dataset_contract.py` | Dataset v1 contract 測試 |
| `offline/tests/test_dataset_loader.py` | loader、錯誤輸入及安全性測試 |

### 2.2 Writer 規則

`BinaryWriter` 支援：

- raw bytes 與每 byte 一個 `0`／`1` 的 bit stream。
- little-endian `int16`、`int32`、`float32`、`float64`。
- complex64，以 little-endian `float32 I, float32 Q` 交錯儲存。

`NpyWriter` 支援 Dataset v1 使用的 `uint8`、`int16`、`int32`、`float32`、
`float64` 與 `complex64`。輸出固定為 NumPy v1.0、C-order，multi-byte dtype
明確標示 little-endian。

OpenISAC C++ grid 的連續記憶體順序為：

```text
[ofdm_symbol][subcarrier]
```

Dataset v1 對外的 canonical shape 為：

```text
(subcarrier, ofdm_symbol)
```

`write_complex64_grid_symbol_major()` 在寫檔時執行轉置。分析程式不可再自行交換
兩個軸。

Writer 預設拒絕覆寫既有檔案，也會拒絕下列無效輸入：

- bit stream 中含有 `0`、`1` 以外的值。
- null data pointer 搭配非零元素數。
- shape 的元素總數和實際資料數不同。
- 不安全或已存在的輸出目標。

### 2.3 Loader 規則

`DatasetLoader` 提供：

- `list_nodes()`、`list_roles()`、`list_frames()` 與 `get_frame()`。
- `.npy` memory mapping、raw bytes 與 interleaved IQ 載入。
- Dataset／frame major version 檢查。
- index identity 重複、path traversal、缺少 artifact、dtype／shape 不一致檢查。
- raw IQ 長度、bit 值與 config snapshot SHA-256 驗證。
- 忽略尚未 commit 的 `.partial.*` frame directory。
- 由 index 缺口及 recorder event 回報 capture gap。

## 3. 測試需求

Phase 0 的 core-only 測試不需要 UHD、AFF3CT、FFTW、ZeroMQ 或 yaml-cpp。最低需求：

- CMake 3.18 以上。
- 支援 C++17 的編譯器（Ubuntu 可使用 GCC／G++）。
- Python 3.10 以上。
- NumPy。

所有命令都應從 repository root 執行。

## 4. 執行 Phase 0 測試

### 4.1 Python contract 與 loader

```bash
python3 -B -m unittest \
  offline.tests.test_dataset_contract \
  offline.tests.test_dataset_loader
```

這組測試會建立 temporary synthetic datasets，不會寫入 repository 的 `capture/`。

### 4.2 C++ writer 與 C++／Python 互通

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

`OfflineWriterCppUnit` 驗證實際 byte order、NPY header、dtype、shape、complex IQ、
grid transpose 及錯誤輸入。

`OfflineWriterPythonInterop` 由 C++ fixture 寫檔，再由 NumPy 與
`DatasetLoader` 讀回，確認：

- NumPy dtype 與 shape 完全一致。
- 陣列為 C-contiguous。
- complex IQ、bits 與 payload round-trip 一致。
- C++ 的 symbol-major grid 正確轉成 Dataset canonical grid。

### 4.3 歷史 Phase 0 提交

若測試的是完成提交 `2ce67d2` 本身，該版本 CMake 註冊兩個 CTest：

```bash
ctest --test-dir build-phase0 --output-on-failure
```

預期結果為 `100% tests passed, 0 tests failed out of 2`。Python contract／loader
仍應另外使用 4.1 的命令執行。

目前 `main` 已包含後續階段，若不加 `-R`，CTest 數量會多於兩個；這不代表
Phase 0 測試異常。

## 5. 成功定義

Phase 0 只有在以下條件全部成立時才算成功：

1. CMake configure 與 C++ build 的 exit code 都是 `0`。
2. Python unittest 最後顯示 `OK`，沒有 failure 或 error。
3. Phase 0 的兩個 CTest 都是 `Passed`。
4. 跨語言測試顯示
   `C++ writer -> NumPy -> DatasetLoader interoperability: OK`。
5. 測試沒有在 repository `capture/` 留下 fixture，且 temporary data 能正常清理。

單純「成功產生檔案」不等於通過：dtype、byte order、shape、axis order 和
loader validation 必須同時正確。

## 6. 常見失敗

| 現象 | 檢查方向 |
|---|---|
| CMake 找不到 Python | 確認 `python3 --version` 為 3.10 以上，必要時指定 `-DPython3_EXECUTABLE=...` |
| Python 顯示 `No module named numpy` | 在執行測試的同一個 Python 環境安裝 NumPy |
| NPY dtype 顯示 native endian | Writer 必須使用 `<i2`、`<i4`、`<f4`、`<f8`、`<c8` |
| grid shape 或值轉置錯誤 | 確認輸入是 `[symbol][subcarrier]`，輸出是 `(subcarrier, ofdm_symbol)` |
| existing file 錯誤 | Writer 預設不覆寫；測試應使用新的 temporary directory |
| loader 拒絕資料集 | 先看 `DatasetLoader.validate()` 的 errors，再檢查 schema、index、artifact metadata 與 SHA-256 |
