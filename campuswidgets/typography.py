DEFAULT_FONT_SIZE = 13
MIN_FONT_SIZE = 11
MAX_FONT_SIZE = 20


def scaled_size(original, font_size):
    return round(original * font_size / DEFAULT_FONT_SIZE)


def font_stylesheet(font_size):
    return f"""
        QWidget {{ font-size: {font_size}px; }}
        QLabel#brand {{ font-size: {scaled_size(21, font_size)}px; font-weight: bold; }}
        QLabel#countdownCardTitle {{ font-size: {scaled_size(14, font_size)}px; }}
        QLabel#remaining {{ font-size: {scaled_size(26, font_size)}px; font-weight: bold; }}
        QLabel[fontRole="countdownDate"] {{ font-size: {scaled_size(11, font_size)}px; }}
        QLabel#departureDigits {{ font-size: {scaled_size(19, font_size)}px; font-weight: bold; }}
        QLabel#quotaDigits {{ font-size: {scaled_size(22, font_size)}px; font-weight: bold; }}
        QLabel#pomodoroTotalValue {{ font-size: {scaled_size(24, font_size)}px; font-weight: bold; }}
    """
