import bpy
import json
import math
import os

from . import destiny_importer as globals
from . import helper_functions as Helpers
from .api import action_fcurves

def read_timeline():
    path = os.path.join(globals.AssetsPath, f'{globals.Cfg["MeshName"]}_timeline.json')
    if not os.path.isfile(path):
        Helpers.log(f"No cinematic timeline found at '{path}', the frame range and scene markers are not set")
        return None

    with open(path, 'r') as f:
        return json.load(f)

def setup_cinematic(self):
    scene = bpy.context.scene
    timeline = read_timeline()

    if timeline:
        scene.render.fps = int(round(timeline.get("FrameRate", 30)))
        scene.render.fps_base = 1.0

        scene.frame_start = 1
        scene.frame_end = int(timeline["TotalFrames"]) + 1

        for entry in timeline.get("Scenes", []):
            name = f'Scene {entry["Index"] + 1}'
            frame = 1 + int(entry["StartFrame"])
            marker = scene.timeline_markers.get(name)
            if marker is None:
                scene.timeline_markers.new(name, frame=frame)
            else:
                marker.frame = frame

        scene.frame_set(scene.frame_start)
        Helpers.log(f"Cinematic: {len(timeline.get('Scenes', []))} scenes, {timeline.get('Seconds', 0):.1f} seconds, frames {scene.frame_start}-{scene.frame_end}")

    collection = globals.ImportCollection
    cameras = [obj for obj in (collection.all_objects if collection else bpy.data.objects) if obj.type == 'CAMERA']
    if not cameras:
        Helpers.log("The cinematic has no camera")
        return

    camera = cameras[0]
    scene.camera = camera

    camera.rotation_mode = 'XYZ'
    camera.rotation_euler.z += math.radians(90)
    camera.data.clip_start = 0.1
    camera.data.clip_end = 100000.0

    camera.data.sensor_fit = 'AUTO'
    camera.data.sensor_width = float(timeline.get("SensorWidth", 24.89)) if timeline else 24.89
    camera.data.sensor_height = float(timeline.get("SensorHeight", 24.89 * 24 / 36)) if timeline else 24.89 * 24 / 36
    Helpers.log(f"Cinematic camera: {camera.name}")

    if timeline:
        add_camera_depth_of_field(camera, timeline)

def add_camera_depth_of_field(camera, timeline):
    info = timeline.get("Camera")
    if not info or not info.get("FocusDistance") or not info.get("FStop"):
        return

    dof = camera.data.dof
    dof.use_dof = True

    key_values(dof, "focus_distance", info["FocusDistance"], 1)
    fstops = [f * 10 for f in info["FStop"]] # eh, not perfect but it looks good enough i guess
    key_values(dof, "aperture_fstop", fstops, 1)

    animation = camera.data.animation_data
    if animation and animation.action:
        for fcurve in action_fcurves(animation.action):
            if fcurve.data_path.startswith("dof."):
                for point in fcurve.keyframe_points:
                    point.interpolation = 'LINEAR'

    Helpers.log_debug(f"Cinematic camera depth of field: focus distance {min(info['FocusDistance']):.2f} - {max(info['FocusDistance']):.2f}, f-stop {min(fstops):.2f} - {max(fstops):.2f}")

def key_values(owner, property_name, values, first_frame):
    last = len(values) - 1
    for i, value in enumerate(values):
        # the middle of a run of the same value
        if 0 < i < last and value == values[i - 1] and value == values[i + 1]:
            continue

        setattr(owner, property_name, value)
        owner.keyframe_insert(data_path=property_name, frame=first_frame + i)
