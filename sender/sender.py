#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QR文件传输系统 - 发送方
功能：将文件编码为二维码序列并可视化展示
"""

import os
import sys
import uuid
import time
import json
import hashlib
import argparse
from pathlib import Path
import py7zr
import qrcode
import base64
from PIL import Image, ImageDraw, ImageFont

# 常量定义
MAX_CHUNK_SIZE = 1212  # QR码版本40最大容量 (实测超过1212会变成版本41)

# 添加项目根目录到路径
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.constants import PROTOCOL_VERSION, CHUNK_SIZE, QR_VERSION, QR_ERROR_CORRECTION

class QRSender:
    """QR码发送器类"""
    
    def __init__(self, file_path, output_dir=None, qr_size=708, interval=1.5, redundancy=0.1, chunk_size=None):
        """
        初始化QR发送器
        
        Args:
            file_path: 要传输的文件路径
            output_dir: 二维码输出目录（可选）
            qr_size: 二维码尺寸（默认708像素）
            interval: 二维码切换间隔（秒）
            redundancy: 冗余分片比例
            chunk_size: 自定义分片大小（可选）
        """
        self.file_path = Path(file_path)
        self.output_dir = Path(output_dir) if output_dir else None
        self.qr_size = qr_size
        self.interval = interval
        self.redundancy = redundancy
        
        # 验证分片大小
        if chunk_size and chunk_size > MAX_CHUNK_SIZE:
            raise ValueError(f"分片大小不能超过 {MAX_CHUNK_SIZE} (超过此值会导致QR码版本超过40)")
        self.chunk_size = chunk_size if chunk_size else CHUNK_SIZE
        
        # 验证文件大小
        if not self.file_path.exists():
            raise FileNotFoundError(f"文件不存在: {self.file_path}")
        
        file_size = self.file_path.stat().st_size
        if file_size > 2 * 1024 * 1024:  # 2MB
            raise ValueError(f"文件大小超过2MB限制: {file_size/1024/1024:.2f}MB")
            
        # 创建文件ID
        self.file_id = str(uuid.uuid4())[:8]  # 短UUID
        self.chunks = []
        self.qr_codes = []
        
        # 如果指定了输出目录，确保它存在
        if self.output_dir:
            self.output_dir.mkdir(parents=True, exist_ok=True)
    
    def compress_file(self):
        """使用7z压缩文件（LZMA2算法）"""
        print(f"正在压缩文件: {self.file_path.name}...")
        compressed_path = Path(f"/tmp/{self.file_id}.7z")
        
        # 使用py7zr进行压缩
        with py7zr.SevenZipFile(compressed_path, 'w', filters=[
            {'id': py7zr.FILTER_LZMA2, 'dict_size': 128 * 1024 * 1024}
        ]) as archive:
            archive.write(self.file_path, self.file_path.name)
        
        return compressed_path
    
    def encode_to_base85(self, file_path):
        """将文件编码为Base85格式"""
        print("正在进行Base85编码...")
        with open(file_path, 'rb') as f:
            binary_data = f.read()
            # 确保数据长度是4的倍数（Base85编码要求）
            if len(binary_data) % 4 != 0:
                binary_data += b'\x00' * (4 - len(binary_data) % 4)
            encoded_data = base64.b85encode(binary_data).decode('utf-8')
        return encoded_data
    
    def split_into_chunks(self, encoded_data):
        """将编码后的数据分割成块"""
        print("正在分片数据...")
        
        # 精确计算元数据大小 (使用示例元数据计算)
        sample_metadata = {
            "v": PROTOCOL_VERSION,
            "id": "12345678",  # 8字符
            "t": 999,  # 最大3位数
            "s": 999,  # 最大3位数
            "h": "abcdef",  # 6字符
            "r": 999  # 冗余块序号 (最大3位数)
        }
        metadata_size = len(json.dumps(sample_metadata)) + 1  # 加1是分隔符|
        effective_chunk_size = self.chunk_size - metadata_size
        
        if effective_chunk_size <= 0:
            raise ValueError(f"分片大小过小，无法容纳元数据。请增加分片大小。")
            
        # 分割成指定大小的块，考虑元数据开销
        chunks = [encoded_data[i:i+effective_chunk_size] for i in range(0, len(encoded_data), effective_chunk_size)]
        
        # 计算冗余块数量
        redundant_count = int(len(chunks) * self.redundancy)
        total_chunks = len(chunks) + redundant_count
        
        # 为每个块添加元数据
        result = []
        for i, chunk in enumerate(chunks):
            # 计算块的哈希值（SHA256的前6个字节）
            chunk_hash = hashlib.sha256(chunk.encode()).hexdigest()[:6]
            
            # 创建元数据
            metadata = {
                "v": PROTOCOL_VERSION,
                "id": self.file_id,
                "t": total_chunks,
                "s": i,
                "h": chunk_hash
            }
            
            # 将元数据和数据合并
            chunk_with_meta = json.dumps(metadata) + "|" + chunk
            
            # 验证最终数据块大小
            if len(chunk_with_meta) > MAX_CHUNK_SIZE:
                print(f"警告: 数据块{i}添加元数据后大小({len(chunk_with_meta)})超出限制({MAX_CHUNK_SIZE})，尝试调整...")
                # 如果超出限制，尝试截断数据
                max_data_size = MAX_CHUNK_SIZE - len(json.dumps(metadata)) - 1  # 减去元数据和分隔符
                if max_data_size <= 0:
                    raise ValueError(f"元数据过大，无法容纳任何数据。请检查元数据结构。")
                # 截断数据
                chunk = chunk[:max_data_size]
                # 重新计算哈希
                chunk_hash = hashlib.sha256(chunk.encode()).hexdigest()[:6]
                metadata["h"] = chunk_hash
                # 重新组合
                chunk_with_meta = json.dumps(metadata) + "|" + chunk
                
                # 再次验证大小
                if len(chunk_with_meta) > MAX_CHUNK_SIZE:
                    raise ValueError(f"无法调整数据块{i}大小到限制内。最终大小: {len(chunk_with_meta)} (限制: {MAX_CHUNK_SIZE})")
                
            result.append(chunk_with_meta)
        
        # 添加冗余块（简单复制前面的块）
        for i in range(redundant_count):
            original_idx = i % len(chunks)
            chunk_data = chunks[original_idx]
            chunk_hash = hashlib.sha256(chunk_data.encode()).hexdigest()[:6]
            
            metadata = {
                "v": PROTOCOL_VERSION,
                "id": self.file_id,
                "t": total_chunks,
                "s": len(chunks) + i,  # 冗余块的序号
                "h": chunk_hash,
                "r": original_idx  # 标记这是哪个块的冗余
            }
            
            chunk_with_meta = json.dumps(metadata) + "|" + chunk_data
            
            # 验证冗余块大小
            if len(chunk_with_meta) > MAX_CHUNK_SIZE:
                print(f"警告: 冗余块{len(chunks)+i}添加元数据后大小({len(chunk_with_meta)})超出限制({MAX_CHUNK_SIZE})，尝试调整...")
                # 如果超出限制，尝试截断数据
                max_data_size = MAX_CHUNK_SIZE - len(json.dumps(metadata)) - 1  # 减去元数据和分隔符
                if max_data_size <= 0:
                    raise ValueError(f"元数据过大，无法容纳任何数据。请检查元数据结构。")
                # 截断数据
                chunk_data = chunk_data[:max_data_size]
                # 重新计算哈希
                chunk_hash = hashlib.sha256(chunk_data.encode()).hexdigest()[:6]
                metadata["h"] = chunk_hash
                # 重新组合
                chunk_with_meta = json.dumps(metadata) + "|" + chunk_data
                
                # 再次验证大小
                if len(chunk_with_meta) > MAX_CHUNK_SIZE:
                    raise ValueError(f"无法调整冗余块{len(chunks)+i}大小到限制内。最终大小: {len(chunk_with_meta)} (限制: {MAX_CHUNK_SIZE})")
                
            result.append(chunk_with_meta)
        
        return result
    
    def generate_qr_codes(self):
        """为每个数据块生成QR码"""
        print(f"正在生成QR码 (共{len(self.chunks)}个数据块)...")
        qr_codes = []
        start_time = time.time()
        
        for i, chunk in enumerate(self.chunks):
            # 校验数据块大小
            if len(chunk) > MAX_CHUNK_SIZE:
                raise ValueError(f"数据块{i}大小({len(chunk)})超出最大限制({MAX_CHUNK_SIZE})，请减小分片大小")
                
            # 创建QR码
            qr = qrcode.QRCode(
                version=QR_VERSION,
                error_correction=QR_ERROR_CORRECTION,
                box_size=4,
                border=4,
            )
            
            # 检查数据块大小是否超过限制
            if len(chunk) > self.chunk_size:
                raise ValueError(f"数据块{i}大小({len(chunk)})超出限制({self.chunk_size})")
            # 添加数据并生成QR码
            qr.add_data(chunk, optimize=0)
            try:
                # 强制使用指定版本或自动适应
                qr.make(fit=True if QR_VERSION is None else False)
                print(f"进度: {i+1}/{len(self.chunks)}", end='\r')
            except qrcode.exceptions.DataOverflowError:
                # 如果数据溢出，报错而不是跳过
                raise ValueError(f"数据块 {i+1} 太大，无法生成QR码 (大小: {len(chunk)})")
            
            # 生成图像
            img = qr.make_image(fill_color="black", back_color="white")
            img = img.resize((self.qr_size, self.qr_size))

            # 添加进度信息
            img_with_info = self.add_info_to_image(img, i+1, len(self.chunks))
            qr_codes.append(img_with_info)

            # 如果指定了输出目录，保存图像
            if self.output_dir:
                img_path = self.output_dir / f"qr_{self.file_id}_{i:04d}.png"
                img_with_info.save(img_path)
                print(f"已保存: {img_path}")
        
        return qr_codes

    def add_info_to_image(self, img, current, total):
        """在QR码图像上添加进度信息"""
        # 创建一个带有额外空间的新图像
        new_height = img.height + 40
        new_img = Image.new('RGB', (img.width, new_height), color='white')
        new_img.paste(img, (0, 0))

        # 添加文本
        draw = ImageDraw.Draw(new_img)
        try:
            font = ImageFont.truetype("DejaVuSans.ttf", 20)
        except IOError:
            font = ImageFont.load_default()

        text = f"文件: {self.file_path.name} ({current}/{total})"
        draw.text((10, img.height + 10), text, fill='black', font=font)

        return new_img
  
    def process(self):
        """处理文件并生成QR码序列"""
        start_time = time.time()
        
        # 压缩文件
        compressed_file = self.compress_file()
        
        # Base85编码
        encoded_data = self.encode_to_base85(compressed_file)
        
        # 分片
        self.chunks = self.split_into_chunks(encoded_data)
        
        # 生成QR码
        self.qr_codes = self.generate_qr_codes()
        
        # 删除临时压缩文件
        compressed_file.unlink()
        
        end_time = time.time()
        print(f"处理完成，耗时: {end_time - start_time:.2f}秒")
        print(f"文件ID: {self.file_id}")
        print(f"总分片数: {len(self.chunks)}")
        
        return self.qr_codes
    
    def run(self, display=True):
        """
        运行发送器

        Args:
            display: 是否自动显示QR码序列（默认True）
        """
        qr_codes = self.process()

        if display:
            # 导入显示模块并显示QR码（QR码已包含进度信息）
            from qr_display import display_qr_codes
            display_qr_codes(qr_codes, self.interval)

        return qr_codes


def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="QR文件传输系统 - 发送方")
    parser.add_argument("file", help="要传输的文件路径")
    parser.add_argument("--output", help="QR码输出目录")
    parser.add_argument("--size", type=int, default=708, help="QR码尺寸 (默认: 708)")
    parser.add_argument("--interval", type=float, default=1.5, help="QR码切换间隔 (默认: 1.5秒)")
    parser.add_argument("--redundancy", type=float, default=0.1, help="冗余分片比例 (默认: 0.1)")
    parser.add_argument("--chunk-size", type=int, help="分片大小 (默认: 使用常量定义的800，最大不超过1212)")
    parser.add_argument("--debug", action="store_true", help="启用调试模式")
    
    args = parser.parse_args()
    
    try:
        if args.debug:
            import logging
            logging.basicConfig(level=logging.DEBUG)
            
        # 验证分片大小参数
        if args.chunk_size and args.chunk_size > MAX_CHUNK_SIZE:
            print(f"错误: 分片大小不能超过 {MAX_CHUNK_SIZE} (当前设置: {args.chunk_size})")
            print(f"提示: 分片大小超过1212会导致QR码版本超出支持范围(1-40)")
            sys.exit(1)
            
        sender = QRSender(
            args.file,
            output_dir=args.output,
            qr_size=args.size,
            interval=args.interval,
            redundancy=args.redundancy,
            chunk_size=args.chunk_size
        )
        sender.run()
    except Exception as e:
        print(f"错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
