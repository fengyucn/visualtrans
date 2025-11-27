#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
QR文件传输系统 - 公共常量
"""

import qrcode

# 协议版本
PROTOCOL_VERSION = 1

# 分片大小（字符数）
CHUNK_SIZE = 800

# QR码版本（1-40，None表示自动适应）
QR_VERSION = None

# QR码纠错级别
QR_ERROR_CORRECTION = qrcode.constants.ERROR_CORRECT_H