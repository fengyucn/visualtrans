#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QR码显示模块 - OpenCV版本
功能：使用OpenCV显示QR码序列，更好的兼容性
"""

import os
import sys
import time
import glob
import argparse
import cv2
import numpy as np
from PIL import Image


class QRDisplayCV:
    """QR码显示器类 - OpenCV版本"""

    def __init__(self, qr_codes, interval=1.5):
        """
        初始化QR显示器

        Args:
            qr_codes: QR码图像列表
            interval: QR码切换间隔（秒）
        """
        self.qr_codes = qr_codes
        self.interval = interval

        if not self.qr_codes:
            raise ValueError("QR code list cannot be empty")

    def display(self):
        """显示QR码序列（OpenCV窗口）"""
        print("Starting QR code display...")

        # 创建窗口
        window_name = "QR File Transfer - Sender"
        cv2.namedWindow(window_name, cv2.WINDOW_NORMAL)

        # 尝试全屏显示
        try:
            cv2.setWindowProperty(window_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN)
        except:
            print("Cannot set fullscreen, using window mode")

        current_frame = 0
        last_update = time.time()
        paused = False
        speed_multiplier = 1.0

        print("Controls:")
        print("  Space: Pause/Resume")
        print("  Up/Down: Adjust speed")
        print("  ESC: Exit")
        print("  q: Exit")

        while True:
            # 计算显示时间
            current_time = time.time()

            # 更新帧
            if not paused and current_time - last_update > self.interval / speed_multiplier:
                current_frame = (current_frame + 1) % len(self.qr_codes)
                last_update = current_time
                print(f"Progress: {current_frame + 1}/{len(self.qr_codes)}", end='\r')

            # 将PIL图像转换为OpenCV格式
            pil_image = self.qr_codes[current_frame]

            # 转换PIL RGB图像到OpenCV BGR格式
            if pil_image.mode == 'RGB':
                cv_image = cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGB2BGR)
            elif pil_image.mode == 'L':
                cv_image = np.array(pil_image)
            else:
                cv_image = cv2.cvtColor(np.array(pil_image), cv2.COLOR_RGBA2BGR)

            # 在图像右下角显示状态信息（避免遮挡QR码）
            height, width = cv_image.shape[:2]

            # 计算文字位置（右对齐）
            font = cv2.FONT_HERSHEY_SIMPLEX
            status_text = f"{current_frame + 1}/{len(self.qr_codes)} {'PAUSED' if paused else 'PLAY'} {speed_multiplier:.1f}x"
            (status_width, status_height), _ = cv2.getTextSize(status_text, font, 0.6, 2)
            status_x = width - status_width - 10
            status_y = height - 25
            cv2.putText(cv_image, status_text, (status_x, status_y), font, 0.6, (0, 0, 255), 2)

            # 控制文字放在状态文字上方，更小字体
            control_text = "Space:Pause Up/Down:Speed ESC:Exit"
            (control_width, control_height), _ = cv2.getTextSize(control_text, font, 0.4, 1)
            control_x = width - control_width - 10
            control_y = height - 10
            cv2.putText(cv_image, control_text, (control_x, control_y), font, 0.4, (0, 0, 255), 1)

            # 显示图像
            cv2.imshow(window_name, cv_image)

            # 处理按键
            key = cv2.waitKey(30) & 0xFF

            if key == 27 or key == ord('q'):  # ESC或q键退出
                break
            elif key == 32:  # 空格键暂停/继续
                paused = not paused
                print(f"\n{'PAUSED' if paused else 'RESUMED'} display")
            elif key == 82 or key == 0:  # 上键 (不同系统的键值)
                speed_multiplier = min(3.0, speed_multiplier + 0.5)
                print(f"\nSpeed adjusted to: {speed_multiplier:.1f}x")
            elif key == 84 or key == 1:  # 下键
                speed_multiplier = max(0.5, speed_multiplier - 0.5)
                print(f"\nSpeed adjusted to: {speed_multiplier:.1f}x")

        cv2.destroyAllWindows()
        print("\nQR code display ended")


def load_qr_codes_from_pattern(pattern):
    """
    从文件模式加载QR码图片

    Args:
        pattern: 文件路径模式，支持通配符

    Returns:
        PIL Image对象列表，按文件名排序
    """
    files = sorted(glob.glob(pattern))
    if not files:
        raise FileNotFoundError(f"No matching files found: {pattern}")

    qr_codes = []
    for file_path in files:
        try:
            img = Image.open(file_path)
            qr_codes.append(img)
            print(f"Loaded: {file_path}")
        except Exception as e:
            print(f"Warning: Cannot load image {file_path}: {e}")

    if not qr_codes:
        raise ValueError("Cannot load any QR code images")

    return qr_codes


def load_qr_codes_from_directory(directory):
    """
    从目录加载所有QR码图片

    Args:
        directory: 目录路径

    Returns:
        PIL Image对象列表，按文件名排序
    """
    if not os.path.isdir(directory):
        raise NotADirectoryError(f"Directory does not exist: {directory}")

    # 支持常见的图片格式
    pattern = os.path.join(directory, "*.png")
    return load_qr_codes_from_pattern(pattern)


def display_qr_codes_cv(qr_codes, interval=1.5):
    """
    便利函数：显示QR码序列

    Args:
        qr_codes: QR码图像列表（已包含进度信息）
        interval: 切换间隔
    """
    display = QRDisplayCV(qr_codes, interval)
    display.display()


def main():
    """主函数：支持命令行执行"""
    parser = argparse.ArgumentParser(
        description="QR Code Display Tool - OpenCV Version (Better Compatibility)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Usage Examples:
  # Display single QR code file
  python qr_display_cv.py qr_001.png

  # Display all QR codes in directory
  python qr_display_cv.py -d ./qr_output/

  # Display multiple QR codes using wildcard
  python qr_display_cv.py -p "qr_*.png"

  # Custom display interval
  python qr_display_cv.py -d ./qr_output/ --interval 2.0

  # Display partial QR codes (quick test)
  python qr_display_cv.py -p "qr_[0-9][0-9][0-9].png" --interval 0.3
        """
    )

    # 互斥的输入选项
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument(
        'file', nargs='?',
        help='QR code image file path'
    )
    input_group.add_argument(
        '-d', '--directory',
        help='Directory containing QR code images'
    )
    input_group.add_argument(
        '-p', '--pattern',
        help='QR code file path pattern (supports wildcards)'
    )

    # 可选参数
    parser.add_argument(
        '--interval', type=float, default=1.5,
        help='QR code display interval in seconds (default: 1.5)'
    )
    parser.add_argument(
        '--list', action='store_true',
        help='List found QR code files only, do not display'
    )
    parser.add_argument(
        '--test', action='store_true',
        help='Test mode: display first 10 QR codes only'
    )

    args = parser.parse_args()

    try:
        # 根据参数加载QR码
        if args.file:
            qr_codes = load_qr_codes_from_pattern(args.file)
        elif args.directory:
            qr_codes = load_qr_codes_from_directory(args.directory)
        elif args.pattern:
            qr_codes = load_qr_codes_from_pattern(args.pattern)
        else:
            parser.error("Please specify QR code file, directory, or file pattern")

        print(f"Successfully loaded {len(qr_codes)} QR code images")

        # 测试模式：只保留前10个
        if args.test and len(qr_codes) > 10:
            qr_codes = qr_codes[:10]
            print(f"Test mode: displaying first {len(qr_codes)} QR codes only")

        # 如果只是列出文件，到这里就结束
        if args.list:
            return

        # 显示QR码序列
        print("Controls:")
        print("  Space: Pause/Resume")
        print("  Up/Down: Adjust speed")
        print("  ESC: Exit")
        print("  q: Exit")

        display_qr_codes_cv(qr_codes, args.interval)

    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()