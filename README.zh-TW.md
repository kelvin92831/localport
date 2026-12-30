# localport（繁體中文）

[English](README.md)

在本機查看正在監聽的 TCP port，並以明確確認的方式請求停止開發服務程序。需要 Python 3.10 以上版本，執行時不依賴第三方 Python 套件。

## 使用方式

從已 clone 的專案目錄安裝：

```sh
python -m pip install .
```

Windows 若 `python` 不在 PATH，請改用 `py -m pip install .`。也可以不安裝、直接在專案目錄執行：將以下指令中的 `localport` 換成 `python -m localport`（Windows 可用 `py -m localport`）。

1. 列出目前正在監聽的 TCP port：

   ```sh
   localport list
   ```

2. 檢查指定 port 是否被占用，並查看可取得的程序資訊：

   ```sh
   localport check 3000
   ```

3. 預覽停止某個 port 對應程序的請求；此操作不會停止任何程序：

   ```sh
   localport stop 3000 --dry-run
   ```

4. 停止某個 port 可見的所有擁有者。確認目標無誤後，在提示時輸入 `y`：

   ```sh
   localport stop 3000
   ```

   也可以先用 `localport list` 找 PID，再指定 PID 停止，即使該程序沒有監聽 port 也可使用：

   ```sh
   localport stop --pid 12345
   ```

5. 腳本可使用 JSON 輸出。非互動式環境執行 stop 時，必須明確加上 `--yes`；建議先以 `--dry-run` 預覽：

   ```sh
   localport list --json
   localport stop 3000 --dry-run --json
   localport stop 3000 --yes --json
   ```

執行 `localport --help` 或 `localport stop --help` 查看所有選項。

`list` 與 `check` 都是唯讀操作，一般使用者權限即可執行。`check` 只回報查詢當下可見的 TCP listener；port 狀態可能改變，當下未被占用也不保證稍後一定能成功 bind。

`stop PORT` 會處理該 port 在所有 TCP 位址上可見的擁有者；若有 socket 的擁有者不明，會拒絕執行。`stop --pid PID` 則指定單一程序。兩者都必須互動確認，除非明確指定 `--yes`。輸入被重新導向時，請使用 `--yes` 明確同意停止請求，或用 `--dry-run` 預覽而不送出請求。PID 1、localport 自身程序，以及 Windows PID 4 受保護，不會被停止。

工具回報送出一般關閉請求後，目標應用程式仍可能延遲處理或忽略請求；請再執行 `check` 確認 listener 是否已消失。依 port 停止前會再次核對 socket 擁有權。Linux 在可用時使用 process file descriptor；使用數字 PID 發送訊號的系統，在檢查程序身分與送出訊號之間仍有很小的競態風險。

## 平台行為與限制

| 平台 | Listener 查詢 | 關閉請求 |
| --- | --- | --- |
| Linux | 使用 iproute2 的 `ss`；權限限制可能讓程序擁有者資訊不可見。 | `SIGTERM` |
| macOS | 使用系統提供的 `lsof`；權限限制可能使部分 socket 無法列出。 | `SIGTERM` |
| Windows | 使用原生 IP Helper IPv4／IPv6 TCP table；該 table 不提供程序名稱。 | 對目標程序在目前桌面上的可見頂層視窗送出 `WM_CLOSE`。無視窗的背景服務請在其終端按 Ctrl+C，或使用該應用程式自己的關閉指令；受保護或提高權限的視窗可能拒絕請求。 |

Windows 實作參考 Microsoft 的 [TCP table API](https://learn.microsoft.com/en-us/windows/win32/api/iphlpapi/nf-iphlpapi-getextendedtcptable) 與 [WM_CLOSE 說明](https://learn.microsoft.com/windows/win32/winmsg/wm-close)。

`--json` 可放在子指令前或後。每個指令只會在 stdout 輸出一個 JSON 物件。Listener 記錄包含 `address`、`port`、`pid`、`process`；無法取得的欄位會是 `null`。確認提示與作業系統診斷訊息會輸出到 stderr。

結束碼：0 表示成功；1 表示 `check` 找不到 listener、使用者取消停止，或操作錯誤；2 表示參數錯誤；130 表示操作中斷。

## 開發與測試

執行測試：

```sh
python -m unittest discover -s tests -v
```

專案採 MIT 授權。
