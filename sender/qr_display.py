#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QR码显示模块
功能：独立处理QR码序列的全屏显示
"""

import os
import sys
import time
import glob
import argparse
import pygame
from PIL import Image

# 添加项目根目录到路径
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.font_utils import find_cjk_font


class QRDisplay:
    """QR码显示器类"""

    def __init__(self, qr_codes=None, interval=1.5, frame_provider=None, total=None):
        """
        初始化QR显示器

        Args:
            qr_codes: QR码图像列表（与frame_provider二选一）
            interval: QR码切换间隔（秒）
            frame_provider: 按需渲染函数 provider(index) -> PIL图像（流式，内存O(1)）
            total: 分片总数（使用frame_provider时必填）
        """
        if qr_codes is not None:
            if not qr_codes:
                raise ValueError("QR码列表不能为空")
            self.total = len(qr_codes)
            self.frame_provider = lambda i: qr_codes[i]
        else:
            if frame_provider is None or not total:
                raise ValueError("需要提供qr_codes列表或frame_provider+total")
            self.total = total
            self.frame_provider = frame_provider
        self.interval = interval

    def display(self):
        """显示QR码序列（全屏）"""
        print("开始显示QR码序列...")
        pygame.init()

        # 设置全屏显示
        info = pygame.display.Info()
        screen_width, screen_height = info.current_w, info.current_h
        screen = pygame.display.set_mode((screen_width, screen_height), pygame.FULLSCREEN)
        pygame.display.set_caption("QR文件传输 - 发送方")

        clock = pygame.time.Clock()
        font_path = find_cjk_font()
        if font_path:
            font = pygame.font.Font(font_path, 24)
        else:
            font = pygame.font.SysFont(None, 24)
        running = True
        paused = False
        current_frame = -1
        qr_surface = None
        last_update = 0.0
        speed_multiplier = 1.0

        # 主循环
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        running = False
                    elif event.key == pygame.K_SPACE:
                        paused = not paused
                        print(f"{'暂停' if paused else '继续'}显示")
                    elif event.key == pygame.K_UP:
                        speed_multiplier = min(3.0, speed_multiplier + 0.5)
                        print(f"速度调整为: {speed_multiplier:.1f}x")
                    elif event.key == pygame.K_DOWN:
                        speed_multiplier = max(0.5, speed_multiplier - 0.5)
                        print(f"速度调整为: {speed_multiplier:.1f}x")

            # 更新帧
            if not paused and time.time() - last_update > self.interval / speed_multiplier:
                current_frame = (current_frame + 1) % self.total
                last_update = time.time()
                qr_surface = None  # 触发重新渲染

            # 按需渲染当前帧（流式provider时不预生成全量图像）
            if qr_surface is None:
                img = self.frame_provider(current_frame)
                qr_surface = pygame.image.fromstring(img.tobytes(), img.size, img.mode)

            # 清屏
            screen.fill((255, 255, 255))

            # 居中显示
            qr_rect = qr_surface.get_rect(center=(screen_width//2, screen_height//2))
            screen.blit(qr_surface, qr_rect)

            # 显示控制信息
            status_text = f"{'暂停中' if paused else '播放中'} | {current_frame+1}/{self.total} | 速度: {speed_multiplier:.1f}x | 按空格键暂停/继续 | 上/下键调整速度 | ESC退出"
            status_surface = font.render(status_text, True, (0, 0, 0))
            screen.blit(status_surface, (10, screen_height - 30))

            pygame.display.flip()
            clock.tick(60)

        pygame.quit()
        print("QR码显示结束")


def display_qr_codes(qr_codes, interval=1.5):
    """
    便利函数：显示QR码序列

    Args:
        qr_codes: QR码图像列表（已包含进度信息）
        interval: 切换间隔
    """
    display = QRDisplay(qr_codes, interval)
    display.display()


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
        raise FileNotFoundError(f"未找到匹配的文件: {pattern}")

    qr_codes = []
    for file_path in files:
        try:
            img = Image.open(file_path)
            qr_codes.append(img)
            print(f"已加载: {file_path}")
        except Exception as e:
            print(f"警告: 无法加载图片 {file_path}: {e}")

    if not qr_codes:
        raise ValueError("无法加载任何QR码图片")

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
        raise NotADirectoryError(f"目录不存在: {directory}")

    # 支持常见的图片格式
    pattern = os.path.join(directory, "*.png")
    return load_qr_codes_from_pattern(pattern)


def main():
    """主函数：支持命令行执行"""
    parser = argparse.ArgumentParser(
        description="QR码显示工具 - 单独显示QR码序列",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  # 显示单个QR码文件
  python qr_display.py qr_001.png

  # 显示目录中的所有QR码
  python qr_display.py -d ./qr_output/

  # 使用通配符显示多个QR码
  python qr_display.py -p "qr_*.png"

  # 自定义显示间隔
  python qr_display.py -d ./qr_output/ --interval 2.0
        """
    )

    # 互斥的输入选项
    input_group = parser.add_mutually_exclusive_group(required=True)
    input_group.add_argument(
        'file', nargs='?',
        help='QR码图片文件路径'
    )
    input_group.add_argument(
        '-d', '--directory',
        help='包含QR码图片的目录路径'
    )
    input_group.add_argument(
        '-p', '--pattern',
        help='QR码图片文件路径模式（支持通配符）'
    )

    # 可选参数
    parser.add_argument(
        '--interval', type=float, default=1.5,
        help='QR码切换间隔，单位秒 (默认: 1.5)'
    )
    parser.add_argument(
        '--list', action='store_true',
        help='仅列出找到的QR码文件，不显示'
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
            parser.error("请指定QR码文件、目录或文件模式")

        print(f"成功加载 {len(qr_codes)} 个QR码图片")

        # 如果只是列出文件，到这里就结束
        if args.list:
            return

        # 显示QR码序列
        print("开始显示QR码序列...")
        print("控制说明:")
        print("  空格键: 暂停/继续")
        print("  上/下键: 调整显示速度")
        print("  ESC键: 退出显示")

        display_qr_codes(qr_codes, args.interval)

    except Exception as e:
        print(f"错误: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()