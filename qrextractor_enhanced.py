#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
增强版二维码提取工具
支持使用ffmpeg进行视频处理以提升性能
"""

import cv2
import os
import sys
import hashlib
import subprocess
import shutil
import tempfile
import argparse
from pathlib import Path
import numpy as np

try:
    import zxingcpp
    ZXINGCPP_AVAILABLE = True
except ImportError:
    ZXINGCPP_AVAILABLE = False

try:
    from pyzbar.pyzbar import decode as pyzbar_decode, ZBarSymbol
    PYZBAR_AVAILABLE = True
except ImportError:
    PYZBAR_AVAILABLE = False


def _preprocess(gray):
    """自适应阈值 + 透视校正，用于退化帧重试"""
    thresh = cv2.adaptiveThreshold(
        gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
    )
    try:
        contours, _ = cv2.findContours(thresh, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if contours:
            mc = max(contours, key=cv2.contourArea)
            approx = cv2.approxPolyDP(mc, 0.02 * cv2.arcLength(mc, True), True)
            if len(approx) == 4:
                pts = approx.reshape(4, 2)
                rect = np.zeros((4, 2), dtype="float32")
                s = pts.sum(axis=1)
                rect[0] = pts[np.argmin(s)]
                rect[2] = pts[np.argmax(s)]
                d = np.diff(pts, axis=1)
                rect[1] = pts[np.argmin(d)]
                rect[3] = pts[np.argmax(d)]
                ww = int(max(np.hypot(*(rect[2] - rect[3])), np.hypot(*(rect[1] - rect[0]))))
                hh = int(max(np.hypot(*(rect[1] - rect[2])), np.hypot(*(rect[0] - rect[3]))))
                dst = np.array([[0, 0], [ww - 1, 0], [ww - 1, hh - 1], [0, hh - 1]], np.float32)
                return cv2.warpPerspective(gray, cv2.getPerspectiveTransform(rect, dst), (ww, hh))
    except Exception:
        pass
    return gray


def decode_frame(frame):
    """
    多引擎解码单帧，返回去重后的数据字符串列表。
    策略：原始灰度 → zxingcpp → pyzbar；失败后预处理重试。
    """
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame

    def _try(img):
        texts = []
        if ZXINGCPP_AVAILABLE:
            try:
                for r in zxingcpp.read_barcodes(img):
                    if r.text:
                        texts.append(r.text)
                if texts:
                    return texts
            except Exception:
                pass
        if PYZBAR_AVAILABLE:
            try:
                for r in pyzbar_decode(img, symbols=[ZBarSymbol.QRCODE]):
                    try:
                        texts.append(r.data.decode('utf-8'))
                    except Exception:
                        continue
                if texts:
                    return texts
            except Exception:
                pass
        return []

    texts = _try(gray)
    if not texts:
        texts = _try(_preprocess(gray))
    return texts

def check_ffmpeg():
    """检查系统是否安装了ffmpeg"""
    try:
        subprocess.run(["ffmpeg", "-version"], 
                      stdout=subprocess.DEVNULL, 
                      stderr=subprocess.DEVNULL,
                      check=True)
        return True
    except (subprocess.CalledProcessError, FileNotFoundError):
        return False

def extract_frames_with_ffmpeg(video_path, temp_dir, frame_interval=4):
    """
    使用ffmpeg提取视频帧
    
    Args:
        video_path: 视频文件路径
        temp_dir: 临时目录路径
        frame_interval: 帧间隔（每N帧提取一帧）
    
    Returns:
        bool: 是否成功提取帧
    """
    try:
        # 使用ffmpeg提取帧
        cmd = [
            "ffmpeg", 
            "-i", str(video_path),
            "-vf", f"select=not(mod(n\\,{frame_interval}))",
            "-fps_mode", "vfr",
            "-q:v", "2",  # 高质量JPEG
            str(temp_dir / "frame_%06d.jpg")
        ]
        
        result = subprocess.run(cmd, 
                               capture_output=True, 
                               text=True, 
                               check=True)
        return True
    except subprocess.CalledProcessError as e:
        print(f"ffmpeg执行失败: {e}")
        print(f"错误详情: {e.stderr}")
        return False
    except FileNotFoundError:
        print("错误: 未找到ffmpeg命令，请确保已安装ffmpeg")
        return False

def extract_qr_from_frames(frame_dir, output_dir):
    """
    从帧图像中提取二维码
    
    Args:
        frame_dir: 帧图像目录
        output_dir: 输出目录
    
    Returns:
        int: 提取到的二维码数量
    """
    qr_count = 0
    detected_qr_data = set()
    
    # 获取所有帧图像文件
    frame_files = sorted(frame_dir.glob("frame_*.jpg"))
    total_frames = len(frame_files)
    
    print(f"开始处理 {total_frames} 个帧图像...")
    
    for i, frame_path in enumerate(frame_files):
        # 显示进度
        progress = (i + 1) / total_frames * 100
        print(f"\r处理进度: {progress:.1f}% ({i+1}/{total_frames})", end="", flush=True)
        
        # 读取图像
        frame = cv2.imread(str(frame_path))
        if frame is None:
            continue
            
        # 检测二维码
        decoded_texts = decode_frame(frame)
        if decoded_texts:
            for qr_text in decoded_texts:
                # 获取二维码数据
                qr_data = qr_text.encode('utf-8')
                
                # 检查是否已经处理过相同数据的二维码（基于数据内容而非帧图像）
                data_hash = hashlib.md5(qr_data).hexdigest()
                if data_hash in detected_qr_data:
                    continue
                
                # 添加到已检测集合
                detected_qr_data.add(data_hash)
                
                qr_count += 1
                # 保存二维码图片
                output_path = output_dir / f"qr_{qr_count:04d}.png"
                cv2.imwrite(str(output_path), frame)
                print(f"\n检测到二维码，已保存到: {output_path}")
    
    print(f"\n处理完成，共检测到 {qr_count} 个二维码")
    return qr_count

def extract_qr_from_video_opencv(video_path, output_dir, frame_interval=4):
    """
    使用OpenCV从视频中提取二维码（传统方法）
    
    Args:
        video_path: 视频文件路径
        output_dir: 输出目录
        frame_interval: 帧间隔（每N帧处理一帧）
    """
    # 打开视频文件
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        print("无法打开视频文件")
        return 0

    frame_count = 0
    qr_count = 0
    detected_qr_data = set()
    
    # 获取总帧数用于进度显示
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    
    print(f"开始处理视频，总帧数: {total_frames}")
    
    while True:
        ret, frame = cap.read()
        if not ret:
            break

        frame_count += 1
        
        # 显示进度
        if frame_count % max(1, total_frames // 100) == 0:
            progress = frame_count / total_frames * 100
            print(f"\r处理进度: {progress:.1f}% ({frame_count}/{total_frames})", end="", flush=True)

        # 按间隔处理帧
        if frame_count % frame_interval != 0:
            continue

        # 检测二维码
        decoded_texts = decode_frame(frame)
        if decoded_texts:
            for qr_text in decoded_texts:
                # 获取二维码数据
                qr_data = qr_text.encode('utf-8')
                
                # 检查是否已经处理过相同数据的二维码
                data_hash = hashlib.md5(qr_data).hexdigest()
                if data_hash in detected_qr_data:
                    continue
                
                # 添加到已检测集合
                detected_qr_data.add(data_hash)
                
                qr_count += 1
                # 保存二维码图片
                output_path = output_dir / f"qr_{qr_count:04d}.png"
                cv2.imwrite(str(output_path), frame)
                print(f"\n检测到二维码，已保存到: {output_path}")

    cap.release()
    print(f"\n处理完成，共检测到 {qr_count} 个二维码")
    return qr_count

def extract_qr_from_video(video_path, output_dir, use_ffmpeg=True, frame_interval=4):
    """
    从视频中提取二维码的主函数
    
    Args:
        video_path: 视频文件路径
        output_dir: 输出目录
        use_ffmpeg: 是否使用ffmpeg（默认True）
        frame_interval: 帧间隔（每N帧处理一帧）
    """
    video_path = Path(video_path)
    output_dir = Path(output_dir)
    
    # 确保输出目录存在
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # 验证视频文件是否存在
    if not video_path.exists():
        print(f"错误: 视频文件不存在: {video_path}")
        return
    
    print(f"开始处理视频: {video_path}")
    print(f"输出目录: {output_dir}")
    print(f"帧间隔: 每{frame_interval}帧处理一帧")
    
    if use_ffmpeg and check_ffmpeg():
        print("使用ffmpeg进行视频处理...")
        
        # 创建临时目录用于存储帧
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            
            # 使用ffmpeg提取帧
            if extract_frames_with_ffmpeg(video_path, temp_path, frame_interval):
                # 从帧中提取二维码
                extract_qr_from_frames(temp_path, output_dir)
            else:
                print("ffmpeg处理失败，回退到OpenCV方法...")
                extract_qr_from_video_opencv(video_path, output_dir, frame_interval)
    else:
        if use_ffmpeg:
            print("未检测到ffmpeg，使用OpenCV进行视频处理...")
        else:
            print("使用OpenCV进行视频处理...")
        
        extract_qr_from_video_opencv(video_path, output_dir, frame_interval)

def main():
    """主函数"""
    parser = argparse.ArgumentParser(description="增强版二维码提取工具")
    parser.add_argument("video_path", help="视频文件路径")
    parser.add_argument("output_dir", help="输出目录")
    parser.add_argument("--no-ffmpeg", action="store_true", 
                       help="不使用ffmpeg，强制使用OpenCV处理")
    parser.add_argument("--interval", type=int, default=4, 
                       help="帧间隔（默认: 4，即每4帧处理一帧）")
    
    args = parser.parse_args()
    
    try:
        extract_qr_from_video(
            args.video_path, 
            args.output_dir, 
            use_ffmpeg=not args.no_ffmpeg,
            frame_interval=args.interval
        )
    except Exception as e:
        print(f"处理过程中出现错误: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()