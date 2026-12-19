from io import BytesIO

from PIL import Image, ImageDraw

MAX_STROKE_POINTS = 12000


def _normalize_coordinate(value, limit):
    if type(value) not in (int, float) or not 0 <= value <= limit:
        raise ValueError('Invalid signature coordinate')
    return round(value, 3) or 0


def validate_signature_strokes(strokes):
    if not isinstance(strokes, dict) or strokes.keys() != {'width', 'height', 'paths'}:
        raise ValueError('Invalid signature strokes')
    width, height, paths = strokes['width'], strokes['height'], strokes['paths']
    if (type(width) is not int or not 100 <= width <= 4000 or type(height) is not int or not 50 <= height <= 4000 or
            not isinstance(paths, list) or not 1 <= len(paths) <= 256):
        raise ValueError('Invalid signature dimensions or paths')

    normalized = []
    point_count = 0
    for path in paths:
        if not isinstance(path, list) or not 1 <= len(path) <= 4096:
            raise ValueError('Invalid signature path')
        point_count += len(path)
        if point_count > MAX_STROKE_POINTS:
            raise ValueError('Too many signature points')
        clean_path = []
        for point in path:
            if not isinstance(point, dict) or point.keys() != {'x', 'y'}:
                raise ValueError('Invalid signature point')
            clean_point = {'x': _normalize_coordinate(point['x'], width),
                           'y': _normalize_coordinate(point['y'], height)}
            if not clean_path or clean_path[-1] != clean_point:
                clean_path.append(clean_point)
        normalized.append(clean_path)
    if not any(len(path) > 1 for path in normalized):
        raise ValueError('Signature needs a drawn stroke')
    return {'width': width, 'height': height, 'paths': normalized}


def render_signature(strokes):
    width, height = strokes['width'], strokes['height']
    scale = min(1, 1024 / max(width, height))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    canvas = Image.new('RGBA', size)
    draw = ImageDraw.Draw(canvas)
    for path in strokes['paths']:
        points = [(round(point['x'] * (size[0] - 1) / width), round(point['y'] * (size[1] - 1) / height))
                  for point in path]
        if len(points) > 1:
            draw.line(points, fill='#172535', width=3)
        for x, y in (points[0], points[-1]):
            draw.ellipse((x - 1, y - 1, x + 1, y + 1), fill='#172535')
    output = BytesIO()
    canvas.save(output, format='PNG')
    return output.getvalue()
