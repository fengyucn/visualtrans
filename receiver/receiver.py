#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QR文件传输系统 - 接收方
功能：通过截图识别二维码并重组文件
"""

import os
import sys
import json
import time
import hashlib
import argparse
import sqlite3
import threading
from pathlib import Path
from datetime import datetime
import cv2
import numpy as np
import py7zr
import base64
from PIL import Image

# 尝试导入pyzbar，并提供更好的错误处理
try:
    from pyzbar.pyzbar import decode as pyzbar_decode
except ImportError as e:
    if "Unable to find zbar shared library" in str(e):
        print("错误: 缺少zbar共享库。请安装libzbar0:")
        print("  Ubuntu/Debian: sudo apt-get install libzbar0")
        print("  CentOS/RHEL: sudo yum install zbar")
        print("  Arch Linux: sudo pacman -S zbar")
        print("  macOS: brew install zbar")
        print("或者运行项目根目录下的 ./install.sh 脚本")
        sys.exit(1)
    else:
        print(f"错误: 导入pyzbar失败: {e}")
        sys.exit(1)

from pyzbar.pyzbar import ZBarSymbol
_PYZBAR_HAS_SYMBOLS = True

try:
    import zxingcpp
    ZXINGCPP_AVAILABLE = True
except ImportError:
    ZXINGCPP_AVAILABLE = False

try:
    from pyzxing import BarCodeReader
    PYZXING_AVAILABLE = True
except ImportError:
    PYZXING_AVAILABLE = False
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

# 添加项目根目录到路径
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.constants import PROTOCOL_VERSION

class QRDatabaseManager:
    """QR码数据库管理器"""
    
    def __init__(self, db_path=':memory:'):
        """
        初始化数据库管理器
        
        Args:
            db_path: 数据库路径，默认为内存数据库
        """
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self._create_tables()
    
    def _create_tables(self):
        """创建数据库表（兼容旧库：缺少total列时自动迁移）"""
        with self.lock:
            cursor = self.conn.cursor()
            cursor.execute('''
            CREATE TABLE IF NOT EXISTS fragments (
                id TEXT,
                seq INTEGER,
                data TEXT,
                hash TEXT,
                source TEXT,
                timestamp DATETIME,
                total INTEGER,
                PRIMARY KEY (id, seq)
            )
            ''')
            # 旧库迁移：CREATE TABLE IF NOT EXISTS 不会为已存在的表补列
            cursor.execute('PRAGMA table_info(fragments)')
            columns = {row['name'] for row in cursor.fetchall()}
            if 'total' not in columns:
                cursor.execute('ALTER TABLE fragments ADD COLUMN total INTEGER')
            self.conn.commit()
    
    def insert_fragment(self, file_id, seq, data, hash_value, source, total=None):
        """
        插入一个文件分片
        
        Args:
            file_id: 文件ID
            seq: 分片序号
            data: 分片数据
            hash_value: 哈希值
            source: 来源文件
            total: 声明的总分片数（来自元数据t字段）
        
        Returns:
            bool: 是否成功插入
        """
        try:
            with self.lock:
                cursor = self.conn.cursor()
                cursor.execute(
                    'INSERT OR REPLACE INTO fragments (id, seq, data, hash, source, timestamp, total) '
                    'VALUES (?, ?, ?, ?, ?, ?, ?)',
                    (file_id, seq, data, hash_value, source, datetime.now(), total)
                )
                self.conn.commit()
            return True
        except Exception as e:
            print(f"插入分片失败: {e}")
            return False
    
    def get_file_status(self, file_id):
        """
        获取文件传输状态
        
        Args:
            file_id: 文件ID
        
        Returns:
            dict: 包含状态信息的字典
        """
        with self.lock:
            cursor = self.conn.cursor()
            
            # 获取分片信息：优先使用元数据声明的总数，旧数据回退到MAX(seq)+1
            cursor.execute(
                'SELECT MAX(seq) as max_seq, MAX(total) as declared_total FROM fragments WHERE id = ?',
                (file_id,)
            )
            result = cursor.fetchone()
            if not result or result['max_seq'] is None:
                return {"status": "unknown", "message": "未找到文件"}
            
            total_fragments = result['declared_total'] or (result['max_seq'] + 1)
            
            # 获取已接收分片数
            cursor.execute(
                'SELECT COUNT(DISTINCT seq) as count FROM fragments WHERE id = ?',
                (file_id,)
            )
            received = cursor.fetchone()['count']
            
            # 获取缺失的分片
            cursor.execute(
                'WITH seq_list AS (SELECT seq FROM fragments WHERE id = ? GROUP BY seq) '
                'SELECT seq FROM seq_list WHERE seq < ? ORDER BY seq',
                (file_id, total_fragments)
            )
            existing_seqs = set(row['seq'] for row in cursor.fetchall())
            missing_seqs = [seq for seq in range(total_fragments) if seq not in existing_seqs]
            
            return {
                "status": "complete" if received == total_fragments else "incomplete",
                "file_id": file_id,
                "total": total_fragments,
                "received": received,
                "progress": f"{received}/{total_fragments} ({received/total_fragments*100:.1f}%)",
                "missing": missing_seqs
            }
    
    def get_all_fragments(self, file_id):
        """
        获取文件的所有分片
        
        Args:
            file_id: 文件ID
        
        Returns:
            list: 分片列表，按序号排序
        """
        with self.lock:
            cursor = self.conn.cursor()
            cursor.execute(
                'SELECT * FROM fragments WHERE id = ? ORDER BY seq',
                (file_id,)
            )
            return [dict(row) for row in cursor.fetchall()]
    
    def get_all_files(self):
        """
        获取所有文件ID
        
        Returns:
            list: 文件ID列表
        """
        with self.lock:
            cursor = self.conn.cursor()
            cursor.execute('SELECT DISTINCT id FROM fragments')
            return [row['id'] for row in cursor.fetchall()]
    
    def close(self):
        """关闭数据库连接"""
        if self.conn:
            self.conn.close()


class QRImageProcessor:
    """QR码图像处理器"""
    
    def __init__(self):
        """初始化图像处理器"""
        self.pyzxing_reader = None
        if PYZXING_AVAILABLE:
            try:
                self.pyzxing_reader = BarCodeReader()
            except Exception as e:
                print(f"pyzxing初始化失败: {e}")
    
    def preprocess_image(self, gray):
        """
        图像预处理（自适应阈值 + 透视校正）
        仅在裸图解码失败时调用，用于处理退化图像（摄像头拍摄、反光等）。
        
        Args:
            gray: 灰度图像
        
        Returns:
            处理后的灰度图像
        """
        thresh = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
            cv2.THRESH_BINARY, 11, 2
        )
        
        try:
            contours, _ = cv2.findContours(
                thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
            )
            if contours:
                max_contour = max(contours, key=cv2.contourArea)
                epsilon = 0.02 * cv2.arcLength(max_contour, True)
                approx = cv2.approxPolyDP(max_contour, epsilon, True)
                
                if len(approx) == 4:
                    pts = approx.reshape(4, 2)
                    rect = np.zeros((4, 2), dtype="float32")
                    
                    s = pts.sum(axis=1)
                    rect[0] = pts[np.argmin(s)]
                    rect[2] = pts[np.argmax(s)]
                    
                    diff = np.diff(pts, axis=1)
                    rect[1] = pts[np.argmin(diff)]
                    rect[3] = pts[np.argmax(diff)]
                    
                    widthA = np.sqrt(((rect[2][0] - rect[3][0]) ** 2) + ((rect[2][1] - rect[3][1]) ** 2))
                    widthB = np.sqrt(((rect[1][0] - rect[0][0]) ** 2) + ((rect[1][1] - rect[0][1]) ** 2))
                    maxWidth = max(int(widthA), int(widthB))
                    
                    heightA = np.sqrt(((rect[1][0] - rect[2][0]) ** 2) + ((rect[1][1] - rect[2][1]) ** 2))
                    heightB = np.sqrt(((rect[0][0] - rect[3][0]) ** 2) + ((rect[0][1] - rect[3][1]) ** 2))
                    maxHeight = max(int(heightA), int(heightB))
                    
                    dst = np.array([
                        [0, 0],
                        [maxWidth - 1, 0],
                        [maxWidth - 1, maxHeight - 1],
                        [0, maxHeight - 1]
                    ], dtype="float32")
                    
                    M = cv2.getPerspectiveTransform(rect, dst)
                    warped = cv2.warpPerspective(gray, M, (maxWidth, maxHeight))
                    return warped
        except Exception as e:
            print(f"透视校正失败: {e}")
        
        return gray
    
    def _try_decode(self, gray):
        """
        尝试用所有引擎解码给定灰度图像，首个成功即返回。
        
        Returns:
            结果列表，空列表表示全部失败
        """
        if ZXINGCPP_AVAILABLE:
            try:
                zxing_results = zxingcpp.read_barcodes(gray)
                if zxing_results:
                    results = []
                    for r in zxing_results:
                        if r.text:
                            results.append({"data": r.text, "engine": "zxingcpp"})
                    if results:
                        return results
            except Exception as e:
                print(f"zxingcpp解码出错: {e}")
        
        try:
            pyzbar_results = pyzbar_decode(gray, symbols=[ZBarSymbol.QRCODE] if _PYZBAR_HAS_SYMBOLS else [])
            if pyzbar_results:
                results = []
                for r in pyzbar_results:
                    try:
                        results.append({"data": r.data.decode('utf-8'), "engine": "pyzbar"})
                    except Exception as decode_err:
                        print(f"pyzbar数据解码失败: {decode_err}")
                if results:
                    return results
        except Exception as e:
            print(f"pyzbar解码失败: {e}")
        
        if self.pyzxing_reader:
            try:
                temp_path = f"/tmp/qr_decode_{os.getpid()}.png"
                cv2.imwrite(temp_path, gray)
                zxing_results = self.pyzxing_reader.decode(temp_path)
                try:
                    os.remove(temp_path)
                except OSError:
                    pass
                if zxing_results:
                    results = []
                    for r in zxing_results:
                        if 'raw' in r:
                            results.append({"data": r['raw'], "engine": "pyzxing"})
                    if results:
                        return results
            except Exception as e:
                print(f"pyzxing解码失败: {e}")
        
        return []
    
    def decode_qr_code(self, image_path):
        """
        解码QR码（短路策略 + 预处理降级）
        
        先用原始灰度图解码，失败后启用预处理（阈值+透视校正）再试一次。
        
        Args:
            image_path: 图像路径
        
        Returns:
            解码结果列表
        """
        try:
            image = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
            if image is None:
                print(f"无法读取图像: {image_path}")
                return []
        except Exception as e:
            print(f"解码QR码时出错: {e}")
            return []
        
        # 第一轮：原始灰度图
        results = self._try_decode(image)
        if results:
            return results
        
        # 第二轮：预处理后重试
        preprocessed = self.preprocess_image(image)
        results = self._try_decode(preprocessed)
        if results:
            print(f"预处理后解码成功 (来源: {image_path})")
        
        return results


class QRReceiver:
    """QR码接收器"""
    
    def __init__(self, storage=':memory:', output_dir=None):
        """
        初始化接收器
        
        Args:
            storage: 数据库路径，默认为内存数据库
            output_dir: 输出目录
        """
        self.db_manager = QRDatabaseManager(storage)
        self.image_processor = QRImageProcessor()
        self.output_dir = Path(output_dir) if output_dir else Path.cwd()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        
        # 文件监控
        self.observer = None
        self.monitor_running = False
    
    def process_image(self, img_path):
        """
        处理单张截图
        
        Args:
            img_path: 图像路径
        
        Returns:
            bool: 是否成功处理
        """
        img_path = Path(img_path)
        if not img_path.exists():
            print(f"图像不存在: {img_path}")
            return False
        
        print(f"处理图像: {img_path}")
        results = self.image_processor.decode_qr_code(img_path)
        
        if not results:
            print(f"未在图像中检测到QR码: {img_path}")
            # 保存调试图像
            debug_path = Path(f"/tmp/qr_debug_{int(time.time())}.png")
            cv2.imwrite(str(debug_path), cv2.imread(str(img_path)))
            print(f"调试信息已保存到: {debug_path}")
            return False
        
        success = False
        for result in results:
            try:
                # 解析数据
                data = result["data"]
                engine = result["engine"]
                
                # 分离元数据和实际数据
                parts = data.split('|', 1)
                if len(parts) != 2:
                    continue
                
                metadata_str, chunk_data = parts
                metadata = json.loads(metadata_str)
                
                # 验证协议版本
                if metadata.get("v") != PROTOCOL_VERSION:
                    print(f"不支持的协议版本: {metadata.get('v')}")
                    continue
                
                # 提取元数据
                file_id = metadata.get("id")
                seq = metadata.get("s")
                total = metadata.get("t")
                hash_value = metadata.get("h")
                
                # 验证哈希值
                calculated_hash = hashlib.sha256(chunk_data.encode()).hexdigest()[:6]
                if calculated_hash != hash_value:
                    print(f"哈希值不匹配: {calculated_hash} != {hash_value}")
                    continue
                
                # 存储分片（存储完整的元数据+数据，而不是仅仅chunk_data）
                if self.db_manager.insert_fragment(file_id, seq, data, hash_value, str(img_path), total=total):
                    print(f"成功处理分片 {seq+1}/{total} (文件ID: {file_id}, 引擎: {engine})")
                    success = True
                    
                    # 检查文件是否完成
                    status = self.db_manager.get_file_status(file_id)
                    if status["status"] == "complete":
                        print(f"文件 {file_id} 接收完成！")
                        self.save_file(file_id)
                
            except Exception as e:
                print(f"处理QR码数据时出错: {e}")
        
        return success
    
    def monitor_folder(self, folder_path):
        """
        监控目录自动处理
        
        Args:
            folder_path: 目录路径
        """
        folder_path = Path(folder_path)
        if not folder_path.exists() or not folder_path.is_dir():
            print(f"目录不存在: {folder_path}")
            return
        
        print(f"开始监控目录: {folder_path}")
        
        # 处理现有文件
        for ext in ['*.png', '*.jpg', '*.jpeg']:
            for file_path in folder_path.glob(ext):
                self.process_image(file_path)
        
        # 设置监控
        class ImageHandler(FileSystemEventHandler):
            def __init__(self, receiver):
                self.receiver = receiver
            
            def on_created(self, event):
                if not event.is_directory:
                    file_path = Path(event.src_path)
                    if file_path.suffix.lower() in ['.png', '.jpg', '.jpeg']:
                        # 等待文件写入完成
                        time.sleep(0.5)
                        self.receiver.process_image(file_path)
        
        self.observer = Observer()
        self.observer.schedule(ImageHandler(self), folder_path, recursive=False)
        self.observer.start()
        self.monitor_running = True
        
        try:
            while self.monitor_running:
                time.sleep(1)
        except KeyboardInterrupt:
            self.stop_monitoring()
    
    def stop_monitoring(self):
        """停止监控"""
        if self.observer:
            self.observer.stop()
            self.observer.join()
            self.monitor_running = False
            print("已停止监控")
    
    def process_video(self, video_source=0):
        """
        处理视频流
        
        Args:
            video_source: 视频源，可以是摄像头索引或视频文件路径
        """
        cap = cv2.VideoCapture(video_source)
        if not cap.isOpened():
            print(f"无法打开视频源: {video_source}")
            return
        
        print("开始处理视频流，按 'q' 退出")
        
        last_frame_time = time.time()
        processed_frames = 0
        last_processed_time = time.time()
        
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            
            current_time = time.time()
            fps = 1 / (current_time - last_frame_time) if current_time != last_frame_time else 0
            last_frame_time = current_time
            
            # 每秒最多处理10帧
            if current_time - last_processed_time >= 0.1:
                # 保存帧为临时图像
                temp_path = f"/tmp/frame_{int(time.time()*1000)}.png"
                cv2.imwrite(temp_path, frame)
                
                # 处理图像
                self.process_image(temp_path)
                
                # 删除临时文件
                try:
                    os.remove(temp_path)
                except:
                    pass
                
                processed_frames += 1
                last_processed_time = current_time
            
            # 显示帧
            cv2.putText(
                frame, f"FPS: {fps:.1f}", (10, 30),
                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2
            )
            cv2.imshow('QR Code Scanner', frame)
            
            if cv2.waitKey(1) & 0xFF == ord('q'):
                break
        
        cap.release()
        cv2.destroyAllWindows()
    
    def get_status(self, file_id=None):
        """
        获取传输状态
        
        Args:
            file_id: 文件ID，如果为None则返回所有文件的状态
        
        Returns:
            dict: 状态信息
        """
        if file_id:
            return self.db_manager.get_file_status(file_id)
        else:
            file_ids = self.db_manager.get_all_files()
            return {file_id: self.db_manager.get_file_status(file_id) for file_id in file_ids}
    
    def request_retransmit(self, file_id, missing_seqs):
        """
        生成重传请求
        
        Args:
            file_id: 文件ID
            missing_seqs: 缺失的分片序号列表
        
        Returns:
            str: 重传请求QR码的路径
        """
        import qrcode
        
        # 创建重传请求数据
        request_data = {
            "type": "retransmit",
            "file_id": file_id,
            "missing": missing_seqs
        }
        
        # 生成QR码
        qr = qrcode.QRCode(
            version=1,
            error_correction=qrcode.constants.ERROR_CORRECT_H,
            box_size=10,
            border=4,
        )
        qr.add_data(json.dumps(request_data))
        qr.make(fit=True)
        
        img = qr.make_image(fill_color="black", back_color="white")
        
        # 保存QR码
        output_path = self.output_dir / f"retransmit_{file_id}.png"
        img.save(output_path)
        
        print(f"已生成重传请求QR码: {output_path}")
        return str(output_path)
    
    def save_file(self, file_id, output_dir=None):
        """
        保存重组文件
        
        Args:
            file_id: 文件ID
            output_dir: 输出目录，默认为初始化时指定的目录
        
        Returns:
            str: 保存的文件路径
        """
        if output_dir:
            output_dir = Path(output_dir)
            output_dir.mkdir(parents=True, exist_ok=True)
        else:
            output_dir = self.output_dir
        
        # 获取文件状态
        status = self.db_manager.get_file_status(file_id)
        if status["status"] != "complete":
            missing = status.get('missing', [])
            if missing:
                print(f"文件 {file_id} 不完整，缺少分片: {missing}")
            else:
                print(f"文件 {file_id} 不完整，分片信息不可用")

            # 获取所有分片（包括冗余块）
            fragments = self.db_manager.get_all_fragments(file_id)

            # 尝试使用冗余块恢复缺失分片
            redundant_fragments = [
                f for f in fragments
                if "r" in json.loads(f["data"].split("|")[0])
            ]
            print(f"找到 {len(redundant_fragments)} 个冗余块")

            recovered_count = 0
            for frag in redundant_fragments:
                metadata = json.loads(frag["data"].split("|")[0])
                if metadata["r"] in status["missing"]:
                    # 使用冗余块补充分片
                    if self.db_manager.insert_fragment(
                        file_id, metadata["r"],
                        frag["data"].split("|")[1],
                        metadata["h"],
                        "redundant_recovery",
                        total=metadata.get("t")
                    ):
                        print(f"✓ 使用冗余块恢复分片 {metadata['r']}")
                        recovered_count += 1
                    else:
                        print(f"✗ 冗余块恢复分片 {metadata['r']} 失败（可能已存在）")

            print(f"冗余恢复: 尝试恢复 {len(redundant_fragments)} 个冗余块，成功恢复 {recovered_count} 个分片")

            # 重新检查状态
            status = self.db_manager.get_file_status(file_id)
            if status["status"] != "complete":
                print(f"恢复后仍不完整，缺失分片: {status['missing']}")
                return None
            else:
                print(f"✓ 文件 {file_id} 通过冗余块恢复完成！")
        
        # 获取所有分片
        fragments = self.db_manager.get_all_fragments(file_id)

        # 过滤掉冗余分片，只保留原始分片进行文件重建
        original_fragments = []
        for frag in fragments:
            try:
                metadata = json.loads(frag["data"].split("|")[0])
                # 只包含没有 'r' 字段的原始分片
                if "r" not in metadata:
                    original_fragments.append(frag)
            except (json.JSONDecodeError, IndexError) as e:
                print(f"警告: 跳过无效分片: {e}")
                continue

        # 按序号排序
        original_fragments.sort(key=lambda x: x['seq'])

        print(f"使用 {len(original_fragments)} 个原始分片重建文件")

        # 合并数据（只提取原始数据部分，不包括元数据）
        combined_data = ''.join(fragment['data'].split('|', 1)[1] for fragment in original_fragments)
        
        # Base85解码
        try:
            decoded_data = base64.b85decode(combined_data)
        except Exception as e:
            print(f"Base85解码失败: {e}")
            
            # 保存原始数据用于调试
            debug_path = output_dir / f"{file_id}_debug.txt"
            with open(debug_path, 'w') as f:
                f.write(combined_data)
            print(f"已保存原始数据用于调试: {debug_path}")
            
            # 检查数据长度是否合法
            if len(combined_data) % 5 != 0:
                print(f"警告: Base85数据长度应为5的倍数，实际长度: {len(combined_data)}")
                
                # 尝试修复数据
                fixed_data = combined_data[:len(combined_data) - (len(combined_data) % 5)]
                try:
                    decoded_data = base64.b85decode(fixed_data)
                    print(f"修复后解码成功，数据长度: {len(decoded_data)}字节")
                    return decoded_data
                except Exception as e2:
                    print(f"修复后解码仍然失败: {e2}")
            
            return None
        
        # 保存为7z文件
        compressed_path = output_dir / f"{file_id}.7z"
        with open(compressed_path, 'wb') as f:
            f.write(decoded_data)
        
        print(f"已保存压缩文件: {compressed_path}")
        
        # 解压文件
        try:
            extract_dir = output_dir / file_id
            extract_dir.mkdir(exist_ok=True)
            
            with py7zr.SevenZipFile(compressed_path, 'r') as archive:
                archive.extractall(path=extract_dir)
            
            print(f"已解压文件到: {extract_dir}")
            
            # 获取解压后的文件
            extracted_files = list(extract_dir.glob('*'))
            if extracted_files:
                # 如果只有一个文件，移动到输出目录
                if len(extracted_files) == 1:
                    output_file = output_dir / extracted_files[0].name
                    extracted_files[0].rename(output_file)
                    print(f"已保存文件: {output_file}")
                    return str(output_file)
                else:
                    print(f"已解压多个文件到: {extract_dir}")
                    return str(extract_dir)
        except Exception as e:
            print(f"解压失败: {e}")
        
        return str(compressed_path)
    
    def close(self):
        """关闭接收器"""
        self.stop_monitoring()
        self.db_manager.close()


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="QR文件传输系统 - 接收方")
    parser.add_argument("--db", default=":memory:", help="数据库路径 (默认: 内存数据库)")
    parser.add_argument("--output", default="./output", help="输出目录 (默认: ./output)")
    
    subparsers = parser.add_subparsers(dest="command", help="命令")
    
    # 处理图像命令
    image_parser = subparsers.add_parser("image", help="处理单张图像")
    image_parser.add_argument("path", help="图像路径")
    
    # 监控目录命令
    monitor_parser = subparsers.add_parser("monitor", help="监控目录")
    monitor_parser.add_argument("path", help="目录路径")
    
    # 处理视频命令
    video_parser = subparsers.add_parser("video", help="处理视频流")
    video_parser.add_argument("--source", type=int, default=0, help="视频源 (默认: 0, 即默认摄像头)")
    
    # 状态命令
    status_parser = subparsers.add_parser("status", help="获取传输状态")
    status_parser.add_argument("--id", help="文件ID (可选)")
    
    # 重传请求命令
    retransmit_parser = subparsers.add_parser("retransmit", help="生成重传请求")
    retransmit_parser.add_argument("id", help="文件ID")
    retransmit_parser.add_argument("--missing", help="缺失的分片序号，逗号分隔")
    
    # 保存文件命令
    save_parser = subparsers.add_parser("save", help="保存重组文件")
    save_parser.add_argument("id", help="文件ID")
    
    args = parser.parse_args()
    
    try:
        receiver = QRReceiver(storage=args.db, output_dir=args.output)
        
        if args.command == "image":
            receiver.process_image(args.path)
        
        elif args.command == "monitor":
            receiver.monitor_folder(args.path)
        
        elif args.command == "video":
            receiver.process_video(args.source)
        
        elif args.command == "status":
            status = receiver.get_status(args.id)
            print(json.dumps(status, indent=2))
        
        elif args.command == "retransmit":
            if not args.id:
                print("错误: 必须指定文件ID")
                return
            
            status = receiver.get_status(args.id)
            if status["status"] == "unknown":
                print(f"错误: 未找到文件 {args.id}")
                return
            
            missing_seqs = []
            if args.missing:
                missing_seqs = [int(s) for s in args.missing.split(',')]
            else:
                missing_seqs = status["missing"]
            
            if not missing_seqs:
                print(f"文件 {args.id} 已完整接收，无需重传")
                return
            
            receiver.request_retransmit(args.id, missing_seqs)
        
        elif args.command == "save":
            if not args.id:
                print("错误: 必须指定文件ID")
                return
            
            receiver.save_file(args.id)
        
        else:
            parser.print_help()
        
        receiver.close()
    
    except Exception as e:
        print(f"错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()