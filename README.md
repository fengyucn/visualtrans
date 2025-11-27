# QR文件传输系统

## 协议设计
- **元数据驱动**：完全依赖二维码内的`file_id`、`seq`、`h`等字段，与文件路径无关
- **Base85编码**：自动填充数据确保长度合规（4字节对齐）
- **分片格式**：`JSON元数据|Base85分片数据`

## 发送方特性
1. 自动分片与冗余生成
2. 动态QR码版本适配
3. 实时进度显示
4. 7z压缩+Base85编码

## 接收方特性
1. **多解码器支持**：
   - pyzbar（主用）
   - ZXing（备用）
   - OpenCV（应急）
2. **智能恢复**：
   - 自动利用冗余块补充分片
   - 哈希校验（SHA256前6位）
3. **调试模式**：
   - 失败时保存图像到`/tmp/qr_debug_*.png`
   - 保留原始Base85数据

## 使用示例
```bash
# 发送文件
python sender/sender.py -f 大文件.zip

# 接收方式（任选其一）
python receiver/receiver.py image 截图.png
python receiver/receiver.py monitor 监控目录/
python receiver/receiver.py video
```

## 数据流验证
```mermaid
sequenceDiagram
    participant Sender
    participant QRCode
    participant Receiver
    Sender->>QRCode: 分片+元数据
    QRCode->>Receiver: 图像采集
    Receiver->>Receiver: 多引擎解码
    alt 数据完整
        Receiver->>Receiver: 立即重组文件
    else 数据缺失
        Receiver->>Receiver: 等待冗余块/请求重传
    end
```

## 最新优化
- 2025-08-20：增强Base85编码可靠性
- 2025-08-20：冗余块自动恢复功能
- 2025-08-20：调试日志增强