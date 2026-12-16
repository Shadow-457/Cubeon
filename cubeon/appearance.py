"""Textured Minecraft cuboids with an orthographic orbit camera."""
from dataclasses import dataclass
import math
import os

from PIL import Image, ImageChops, ImageEnhance, ImageMath

from cubeon import skins, capes, cosmetics


@dataclass
class Face:
    vertices: tuple
    normal: tuple
    texture: Image.Image
    detail: bool = False
    joint: str | None = None
    cape_segment: int | None = None


class RenderCancelled(Exception):
    """A newer preview request has replaced this render."""


@dataclass
class ProjectedFace:
    index: int
    points: list
    vertices: list
    normal: tuple
    texture: Image.Image

    @property
    def depth(self):
        return (self.vertices[1][2] + self.vertices[2][2]) / 2

    @property
    def polygon(self):
        origin, horizontal, vertical = self.points
        return [origin, horizontal,
                (horizontal[0] + vertical[0] - origin[0], horizontal[1] + vertical[1] - origin[1]), vertical]

    def depth_at(self, point):
        origin, horizontal, vertical = self.points
        horizontal_x, horizontal_y = horizontal[0] - origin[0], horizontal[1] - origin[1]
        vertical_x, vertical_y = vertical[0] - origin[0], vertical[1] - origin[1]
        determinant = horizontal_x * vertical_y - vertical_x * horizontal_y
        delta_x, delta_y = point[0] - origin[0], point[1] - origin[1]
        across = (delta_x * vertical_y - delta_y * vertical_x) / determinant
        down = (horizontal_x * delta_y - horizontal_y * delta_x) / determinant
        return (self.vertices[0][2] + across * (self.vertices[1][2] - self.vertices[0][2])
                + down * (self.vertices[2][2] - self.vertices[0][2]))


def _box(sheet, origin, dimensions, bounds, inflate=0, mirrored=False, cape=False):
    atlas_x, atlas_y = origin
    width, height, depth = dimensions
    left, bottom, back, right, top, front = bounds
    left, bottom, back = left - inflate, bottom - inflate, back - inflate
    right, top, front = right + inflate, top + inflate, front + inflate
    surfaces = [
        (((left, top, front), (right, top, front), (left, bottom, front)), (0, 0, 1), (depth, depth, width, height)),
        (((right, top, back), (left, top, back), (right, bottom, back)), (0, 0, -1), (2 * depth + width, depth, width, height)),
        (((left, top, back), (left, top, front), (left, bottom, back)), (-1, 0, 0), (0, depth, depth, height)),
        (((right, top, front), (right, top, back), (right, bottom, front)), (1, 0, 0), (depth + width, depth, depth, height)),
        (((left, top, back), (right, top, back), (left, top, front)), (0, 1, 0), (depth, 0, width, depth)),
        (((left, bottom, front), (right, bottom, front), (left, bottom, back)), (0, -1, 0), (depth + width, 0, width, depth)),
    ]
    faces = []
    for vertices, normal, region in surfaces:
        texture_x, texture_y, texture_width, texture_height = region
        if cape and normal[2]:
            texture_x = depth if normal[2] < 0 else 2 * depth + width
        texture = sheet.crop((atlas_x + texture_x, atlas_y + texture_y,
                              atlas_x + texture_x + texture_width, atlas_y + texture_y + texture_height))
        if mirrored:
            texture = texture.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        faces.append(Face(vertices, normal, texture))
    return faces


def _joint_rotation(pivot, pitch, roll=0, yaw=0):
    return (pivot, math.sin(pitch), math.cos(pitch), math.sin(yaw), math.cos(yaw),
            math.sin(roll), math.cos(roll))


def _rotate_joint(vertex, joint, *, direction=False):
    (px, py, pz), sin_x, cos_x, sin_y, cos_y, sin_z, cos_z = joint
    if direction:
        px = py = pz = 0
    x, y, z = vertex[0] - px, vertex[1] - py, vertex[2] - pz
    pitched_y = y * cos_x - z * sin_x
    pitched_z = y * sin_x + z * cos_x
    yawed_x = x * cos_y + pitched_z * sin_y
    yawed_z = -x * sin_y + pitched_z * cos_y
    return (px + yawed_x * cos_z - pitched_y * sin_z,
            py + yawed_x * sin_z + pitched_y * cos_z,
            pz + yawed_z)


def _rotate_vector(vector, pitch, roll=0):
    return _rotate_joint(vector, _joint_rotation((0, 0, 0), pitch, roll))


def _bend_cape(vertex, segment, phase, cape_pitch, *, direction=False):
    """Pose cape panels along one continuous, gently rippling cloth surface."""
    if phase is None:
        return _rotate_joint(vertex, _joint_rotation((0, 23, -2.5), math.radians(cape_pitch)),
                             direction=direction)

    root_pitch = math.radians(cape_pitch + math.sin(phase) * 2.5)
    root_roll = math.radians(math.sin(phase * 0.72) * 1.8)
    if direction:
        # A gentle per-band normal change shades the curve without separating
        # neighboring cloth panels at their shared edges.
        t = (max(0, min(3, int(segment or 0))) + 0.5) / 4
        local_pitch = root_pitch + math.radians(1.7 * math.sin(phase - t * 2.2))
        local_roll = root_roll + math.radians(1.5 * math.sin(phase * 0.82 - t * 2.7))
        return _rotate_vector(vertex, local_pitch, local_roll)

    root = (0.0, 23.0, -2.5)
    relative = tuple(vertex[axis] - root[axis] for axis in range(3))
    posed = _rotate_vector(relative, root_pitch, root_roll)
    t = max(0.0, min(1.0, (23.0 - vertex[1]) / 16.0))
    bend = t * t
    phase_sway = math.sin(phase - t * 1.7) - math.sin(phase)
    phase_flutter = math.sin(phase * 0.82 + t * 2.2) - math.sin(phase * 0.82)
    return (root[0] + posed[0] + phase_sway * 0.45 * t,
            root[1] + posed[1],
            root[2] + posed[2] + phase_flutter * 0.4 * t)



def _voxel_layer(faces, thickness=0.5):
    """Raised texel caps with walls around transparent gaps in the cube net.

    Contiguous caps share one textured quad, and adjacent wall pixels share
    strips. This keeps dense skins small without losing the blocky silhouette.
    Neighbours across cube edges suppress walls inside an opaque corner.
    """
    by_normal = {face.normal: face for face in faces}
    result = []
    for face in faces:
        texture = face.texture
        alpha = texture.getchannel("A")
        if not alpha.getbbox():
            continue
        result.append(face)
        origin, horizontal, vertical = face.vertices
        across = tuple((end - start) / texture.width for start, end in zip(origin, horizontal))
        down = tuple((end - start) / texture.height for start, end in zip(origin, vertical))
        inward = tuple(-component * thickness for component in face.normal)

        def point(x, y):
            return tuple(origin[i] + x * across[i] + y * down[i] for i in range(3))

        def occupied(x, y):
            if 0 <= x < texture.width and 0 <= y < texture.height:
                return alpha.getpixel((x, y)) > 0
            edge = across if x < 0 or x >= texture.width else down
            sign = -1 if x < 0 or y < 0 else 1
            normal = tuple(sign * (1 if value > 0 else -1 if value < 0 else 0) for value in edge)
            neighbour = by_normal[normal]
            position = point(min(texture.width, max(0, x + 0.5)),
                             min(texture.height, max(0, y + 0.5)))
            other_origin, other_horizontal, other_vertical = neighbour.vertices
            delta = tuple(position[i] - other_origin[i] for i in range(3))
            coords = []
            for end, count in ((other_horizontal, neighbour.texture.width),
                               (other_vertical, neighbour.texture.height)):
                axis = tuple(end[i] - other_origin[i] for i in range(3))
                distance = sum(delta[i] * axis[i] for i in range(3)) / sum(value * value for value in axis)
                coords.append(min(count - 1, max(0, int(distance * count))))
            return neighbour.texture.getpixel(tuple(coords))[3] > 0

        # Each run is a wall, textured with its own edge pixels. Its normal
        # points into the transparent neighbour so holes show their thickness.
        for horizontal_wall in (False, True):
            rows = texture.height if horizontal_wall else texture.width
            columns = texture.width if horizontal_wall else texture.height
            axis = down if horizontal_wall else across
            for sign in (-1, 1):
                normal = tuple(sign * (1 if value > 0 else -1 if value < 0 else 0) for value in axis)
                for row in range(rows):
                    start = None
                    for column in range(columns + 1):
                        x, y = (column, row) if horizontal_wall else (row, column)
                        exposed = column < columns and alpha.getpixel((x, y)) > 0 and not occupied(
                            x if horizontal_wall else x + sign,
                            y + sign if horizontal_wall else y)
                        if exposed and start is None:
                            start = column
                        if not exposed and start is not None:
                            edge = row + (sign > 0)
                            if horizontal_wall:
                                first, second = point(start, edge), point(column, edge)
                                third = tuple(first[i] + inward[i] for i in range(3))
                                strip = texture.crop((start, row, column, row + 1))
                            else:
                                first, third = point(edge, start), point(edge, column)
                                second = tuple(first[i] + inward[i] for i in range(3))
                                strip = texture.crop((row, start, row + 1, column))
                            result.append(Face((first, second, third), normal, strip, detail=True))
                            start = None
    return result


class CharacterModel:
    def __init__(self, sheet, *, slim=False, cape=None, cosmetics_faces=(), hidden_layers=()):
        sheet = sheet.convert("RGBA")
        legacy = sheet.height == 32
        arm_width = 3 if slim and not legacy else 4
        parts = [
            ((0, 0), (8, 8, 8), (-4, 24, -4, 4, 32, 4), (32, 0)),
            ((16, 16), (8, 12, 4), (-4, 12, -2, 4, 24, 2), (16, 32)),
            ((40, 16), (arm_width, 12, 4), (-4 - arm_width, 12, -2, -4, 24, 2), (40, 32)),
            ((40, 16) if legacy else (32, 48), (arm_width, 12, 4), (4, 12, -2, 4 + arm_width, 24, 2), (48, 48)),
            ((0, 16), (4, 12, 4), (-4, 0, -2, 0, 12, 2), (0, 32)),
            ((0, 16) if legacy else (16, 48), (4, 12, 4), (0, 0, -2, 4, 12, 2), (0, 48)),
        ]
        self.faces = []
        self.cape_art = None
        self.cape_preview_art = None
        self._arm_pivot = 4 + arm_width / 2
        names = ("head", "body", "right_arm", "left_arm", "right_leg", "left_leg")
        for index, (name, (origin, dimensions, bounds, overlay)) in enumerate(zip(names, parts)):
            mirrored = legacy and index in (3, 5)
            base_faces = _box(sheet, origin, dimensions, bounds, mirrored=mirrored)
            if (not legacy or index == 0) and name not in hidden_layers:
                overlay_faces = _box(sheet, overlay, dimensions, bounds, inflate=0.5)
                base_faces.extend(_voxel_layer(overlay_faces))
            if name == "head" or name in ("right_arm", "left_arm"):
                for face in base_faces:
                    face.joint = name
            self.faces.extend(base_faces)
        if cape is not None:
            cape = cape.convert("RGBA").resize((64, 32), Image.Resampling.NEAREST)
            cape_faces = _box(cape, (0, 0), (10, 16, 1), (-5, 7, -3.5, 5, 23, -2.5), cape=True)
            back_face = cape_faces[1]
            self.cape_preview_art = back_face.texture
            for face in cape_faces:
                start, across, down = face.vertices
                end = tuple(across[axis] + down[axis] - start[axis] for axis in range(3))
                if face.texture.height < 4 or abs(start[1] - down[1]) < 1:
                    face.joint = "cape"
                    face.cape_segment = 3 if face.normal == (0, -1, 0) else 0
                    self.faces.append(face)
                    continue
                bands = 4
                for segment in range(bands):
                    top_px = round(face.texture.height * segment / bands)
                    bottom_px = round(face.texture.height * (segment + 1) / bands)
                    if bottom_px <= top_px:
                        continue
                    top_fraction = top_px / face.texture.height
                    bottom_fraction = bottom_px / face.texture.height

                    def interpolate(first, second, fraction):
                        return tuple(first[axis] + (second[axis] - first[axis]) * fraction
                                     for axis in range(3))

                    texture = face.texture.crop((0, top_px, face.texture.width, bottom_px))
                    texture.info.update(face.texture.info)
                    panel = Face((interpolate(start, down, top_fraction),
                                  interpolate(across, end, top_fraction),
                                  interpolate(start, down, bottom_fraction)),
                                 face.normal, texture, face.detail, "cape", segment)
                    if face is back_face and segment == 0:
                        self.cape_art = texture
                    self.faces.append(panel)
        for cosmetic_face in cosmetics_faces:
            if len(cosmetic_face) == 4:
                vertices, normal, texture, joint = cosmetic_face
            else:
                vertices, normal, texture = cosmetic_face
                joint = None
            self.faces.append(Face(vertices, normal, texture,
                                   detail=bool(texture.info.get("cubeon_preview_detail")),
                                   joint=joint))
        bounds = []
        for face in self.faces:
            if "cubeon_preview_bounds" in face.texture.info:
                bounds.append(face.texture.info["cubeon_preview_bounds"])
            else:
                vertices = (*face.vertices, tuple(face.vertices[1][i] + face.vertices[2][i] - face.vertices[0][i]
                                                  for i in range(3)))
                bounds.append((max(math.hypot(x, z) for x, y, z in vertices),
                               max(abs(y - 16) for x, y, z in vertices)))
        self._orbit_radius = max(radius for radius, height in bounds)
        self._vertical_extent = max(height for radius, height in bounds)

    @classmethod
    def from_config(cls, cfg, default_cape_path=None, cosmetics_dir=None, *, include_cosmetics=True):
        sheet = skins.compose_skin(cfg)
        slim = False
        if cfg.get("active_skin"):
            entry = next((entry for entry in skins.list_custom_skins() if entry.get("filename") == cfg["active_skin"]), {})
            slim = entry.get("model") == "slim" or (entry.get("model") != "classic" and skins._detect_slim_model(sheet))
        cape_path = None
        if cfg.get("active_cape"):
            cape_path = capes.get_cape_path(cfg["active_cape"])
        elif not cfg.get("hide_cubeon_cape"):
            # No custom cape and the shared cape is not hidden -> show the
            # shared Cubeon cape in the preview, exactly as the game does.
            cape_path = default_cape_path
        cape = None
        if cape_path and os.path.isfile(cape_path):
            with Image.open(cape_path) as source:
                cape = source.convert("RGBA")
        if not include_cosmetics:
            return cls(sheet, slim=slim, cape=cape)
        worn = []
        wearables = []
        for slot in cosmetics.SLOTS:
            item = cosmetics.get(cfg.get(f"active_{slot}_item"), cosmetics_dir)
            if item is not None:
                wearables.append(item)
                # These faces are authored in player model space, but the
                # turntable now animates the base head and arms. Bind wearable
                # faces to the same joint so headwear and shoulder pieces do
                # not stay behind while their attachment moves.
                joint = {
                    "head": "head", "face": "head",
                    # Negative X is the preview model's right-arm pivot;
                    # shoulder/hand catalogue anchors sit on that side.
                    "shoulder": "right_arm", "hand": "right_arm",
                }.get(item.get("slot"))
                worn.extend((*face, joint) for face in
                            cosmetics.preview_faces(item, cosmetics_dir, simplify=True))
                worn.extend((*face, joint) for face in
                            cosmetics.preview_faces(item, cosmetics_dir, simplify=True, emissive=True))
        sheet = cosmetics.apply_skin_coverage(sheet, wearables, slim=slim)
        return cls(sheet, slim=slim, cape=cape, cosmetics_faces=worn)

    def project(self, yaw=25, pitch=10, size=(320, 440), *, detail=True, padding=24, textures=None,
                idle_phase=None, cape_pitch=0):
        """Fit the orbit; optional textures reuse a caller's nonempty-face index."""
        yaw, pitch = math.radians(yaw), math.radians(pitch)
        yaw_cos, yaw_sin = math.cos(yaw), math.sin(yaw)
        pitch_cos, pitch_sin = math.cos(pitch), math.sin(pitch)
        scale = min(size[0] / 24, size[1] / 40)
        # Giant wings need room for the full orbit. Fit once for all yaw angles
        # so turning never clips a feather or makes the character zoom in/out.
        if self._orbit_radius > 12 or self._vertical_extent > 20:
            scale = min(scale, (size[0] - padding) / (2 * max(self._orbit_radius, 1)),
                        (size[1] - padding) / (2 * max(1, self._vertical_extent * abs(pitch_cos)
                                                 + self._orbit_radius * abs(pitch_sin))))

        def rotate(vertex, centered=True):
            horizontal, vertical, depth = vertex
            if centered:
                vertical -= 16
            camera_x = horizontal * yaw_cos + depth * yaw_sin
            camera_depth = -horizontal * yaw_sin + depth * yaw_cos
            return (camera_x, vertical * pitch_cos - camera_depth * pitch_sin,
                    vertical * pitch_sin + camera_depth * pitch_cos)

        joints = {}
        if idle_phase is not None:
            # Keep the feet and torso planted while the arms breathe and the
            # head makes a small, relaxed nod and tilt.
            swing = math.sin(idle_phase) * .14
            roll = (1 - math.cos(idle_phase)) * .07
            joints["right_arm"] = _joint_rotation((-self._arm_pivot, 22, 0), swing, -roll)
            joints["left_arm"] = _joint_rotation((self._arm_pivot, 22, 0), -swing, roll)
            head_pitch = math.sin(idle_phase) * math.radians(3.0)
            head_roll = math.sin(idle_phase + .9) * math.radians(1.6)
            head_yaw = math.sin(idle_phase + .35) * math.radians(8.0)
            joints["head"] = _joint_rotation((0, 24, 0), head_pitch, head_roll, head_yaw)
        if cape_pitch:
            joints["cape"] = _joint_rotation((0, 23, -2.5), math.radians(cape_pitch))

        visible = []
        for index, face in enumerate(self.faces):
            if not detail and face.detail:
                continue
            joint = joints.get(face.joint)
            if face.joint == "cape" and face.cape_segment is not None:
                posed_normal = _bend_cape(face.normal, face.cape_segment, idle_phase,
                                          cape_pitch, direction=True)
            else:
                posed_normal = _rotate_joint(face.normal, joint, direction=True) if joint else face.normal
            normal = rotate(posed_normal, centered=False)
            if normal[2] <= 0.001:
                continue
            if textures is None:
                if not face.texture.getbbox():
                    continue
            elif index not in textures:
                continue
            if face.joint == "cape" and face.cape_segment is not None:
                posed_vertices = [_bend_cape(vertex, face.cape_segment, idle_phase,
                                             cape_pitch) for vertex in face.vertices]
            else:
                posed_vertices = [_rotate_joint(vertex, joint) if joint else vertex for vertex in face.vertices]
            vertices = [rotate(vertex) for vertex in posed_vertices]
            projected = [(size[0] / 2 + vertex[0] * scale, size[1] / 2 - vertex[1] * scale) for vertex in vertices]
            visible.append(ProjectedFace(index, projected, vertices, normal, face.texture))
        return visible

    def render(self, yaw=25, pitch=10, size=(320, 440)):
        return render_faces(self.project(yaw, pitch, size), size=size)


def render_faces(faces, textures=None, size=(320, 440), supersample=1, *, cancel=None):
    """Depth-test the same skin, voxel, cape and cosmetic faces in every preview.

    Inflated sleeves intersect the torso and neighbouring limbs. A whole-face
    painter sort cannot hide those intersections; opaque pixels own depth.
    Translucent texels blend afterwards against the finished opaque buffer.
    """
    width, height = size[0] * supersample, size[1] * supersample
    canvas = Image.new("RGBA", (width, height))
    depth_buffer = Image.new("F", canvas.size, -100000)
    translucent = []
    emissions = []
    # Coplanar limb/voxel edges can tie in depth. Use the model's stable face
    # index so those pixels and translucent layers don't depend on submission
    # order when a caller reuses or reverses the projected faces.
    for face in sorted(faces, key=lambda face: (face.depth, face.index)):
        if cancel is not None and cancel.is_set():
            raise RenderCancelled()
        texture = face.texture if textures is None else textures.get(face.index)
        if texture is None:
            continue
        origin, horizontal, vertical = [(x * supersample, y * supersample) for x, y in face.points]
        normal, vertices = face.normal, face.vertices
        horizontal_x, horizontal_y = horizontal[0] - origin[0], horizontal[1] - origin[1]
        vertical_x, vertical_y = vertical[0] - origin[0], vertical[1] - origin[1]
        determinant = horizontal_x * vertical_y - vertical_x * horizontal_y
        if abs(determinant) < 0.01:
            continue
        fourth = (horizontal[0] + vertical[0] - origin[0], horizontal[1] + vertical[1] - origin[1])
        corners = [origin, horizontal, vertical, fourth]
        left = max(0, math.floor(min(point[0] for point in corners)))
        top = max(0, math.floor(min(point[1] for point in corners)))
        right = min(width, math.ceil(max(point[0] for point in corners)))
        bottom = min(height, math.ceil(max(point[1] for point in corners)))
        if right <= left or bottom <= top:
            continue
        inverse_x = texture.width * vertical_y / determinant
        inverse_y = -texture.width * vertical_x / determinant
        inverse_vertical_x = -texture.height * horizontal_y / determinant
        inverse_vertical_y = texture.height * horizontal_x / determinant
        transform = (inverse_x, inverse_y, inverse_x * (left - origin[0]) + inverse_y * (top - origin[1]),
                     inverse_vertical_x, inverse_vertical_y,
                     inverse_vertical_x * (left - origin[0]) + inverse_vertical_y * (top - origin[1]))
        emitting = bool(texture.info.get("cubeon_emissive"))
        lighting = 1 if emitting else 0.72 + 0.28 * max(0, normal[1] * 0.5 + normal[2] * 0.8)
        # Nearest sampling commutes with brightness. Shade only the on-screen
        # pixels instead of copying a potentially megapixel cosmetic atlas.
        tile = texture.transform((right - left, bottom - top), Image.Transform.AFFINE,
                                 transform, resample=Image.Resampling.NEAREST)
        if lighting != 1:
            tile = ImageEnhance.Brightness(tile).enhance(lighting)
        horizontal_depth = vertices[1][2] - vertices[0][2]
        vertical_depth = vertices[2][2] - vertices[0][2]
        depth_x = (vertical_y * horizontal_depth - horizontal_y * vertical_depth) / determinant
        depth_y = (horizontal_x * vertical_depth - vertical_x * horizontal_depth) / determinant
        depth_origin = vertices[0][2] + depth_x * (left + 0.5 - origin[0]) + depth_y * (top + 0.5 - origin[1])
        coordinates_x = Image.new("F", (right - left, 1))
        coordinates_x.putdata(range(right - left))
        coordinates_y = Image.new("F", (1, bottom - top))
        coordinates_y.putdata(range(bottom - top))
        candidate_depth = ImageMath.lambda_eval(
            lambda values: values["horizontal"] * depth_x + values["vertical"] * depth_y + depth_origin,
            horizontal=coordinates_x.resize(tile.size, Image.Resampling.NEAREST),
            vertical=coordinates_y.resize(tile.size, Image.Resampling.NEAREST))
        alpha = tile.getchannel("A")
        if emitting:
            emissions.append((tile, candidate_depth, (left, top, right, bottom)))
            continue
        semi_alpha = alpha.point(list(range(255)) + [0])
        if semi_alpha.getbbox():
            semi_tile = tile.copy()
            semi_tile.putalpha(semi_alpha)
            translucent.append((semi_tile, candidate_depth, (left, top, right, bottom)))
        stored_depth = depth_buffer.crop((left, top, right, bottom))
        visible_pixels = ImageMath.lambda_eval(
            lambda values: (values["candidate"] > values["stored"]) * 255,
            candidate=candidate_depth, stored=stored_depth).convert("L")
        opaque_pixels = ImageChops.multiply(alpha.point([0] * 255 + [255]), visible_pixels)
        tile.putalpha(opaque_pixels)
        canvas.alpha_composite(tile, (left, top))
        depth_buffer.paste(candidate_depth, (left, top), opaque_pixels)
    for tile, candidate_depth, bounds in translucent:
        if cancel is not None and cancel.is_set():
            raise RenderCancelled()
        visible_pixels = ImageMath.lambda_eval(
            lambda values: (values["candidate"] > values["stored"]) * 255,
            candidate=candidate_depth, stored=depth_buffer.crop(bounds)).convert("L")
        tile.putalpha(ImageChops.multiply(tile.getchannel("A"), visible_pixels))
        canvas.alpha_composite(tile, bounds[:2])
    # Emission shares the base surface's depth; preserve occlusion by skin and
    # other cosmetics, then add a small preview bloom around luminous pixels.
    if emissions:
        glow = Image.new("RGBA", canvas.size)
        for tile, candidate_depth, bounds in emissions:
            if cancel is not None and cancel.is_set():
                raise RenderCancelled()
            visible = ImageMath.lambda_eval(
                lambda values: (values["candidate"] >= values["stored"] - .0001) * 255,
                candidate=candidate_depth, stored=depth_buffer.crop(bounds)).convert("L")
            tile.putalpha(ImageChops.multiply(tile.getchannel("A"), visible))
            glow.alpha_composite(tile, bounds[:2])
        from PIL import ImageFilter
        haze = glow.filter(ImageFilter.GaussianBlur(3 * supersample))
        haze.putalpha(haze.getchannel("A").point(lambda value: round(value * .32)))
        canvas.alpha_composite(haze)
        canvas.alpha_composite(glow)
    if supersample > 1:
        canvas = canvas.resize(size, Image.Resampling.BOX)
    return canvas
