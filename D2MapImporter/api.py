import mathutils
import bpy
import os
import json
import re
import time

from . import destiny_importer as globals
from . import materials
from . import helper_functions as Helpers

def import_marathon_weapon():
    Helpers.log(f"Importing Marathon Weapon {globals.Name}")
    parent_armature = None
    attachment_counter = 0
    lookup = Helpers.GetPartObjectLookup()
    for name, mesh in sorted(globals.Cfg["Parts"].items(), key=lambda item: item[1]["SubType"]):
        subtype = mesh["SubType"]
        attachment_bone_index = mesh["AttachmentBoneIndex"]
        if subtype == 2:
            attachment_counter += 1
    
        location = mesh["TranslationOffset"]
        rot = mesh["RotationOffset"]
        quat = mathutils.Quaternion([rot[3], rot[0], rot[1], rot[2]])

        part_materials = mesh["PartMaterials"]
        for part, material in part_materials.items():
            obj = Helpers.GetCfgPart(part, lookup)
            if not obj:
                continue
            # Maybe do for all Marathon imports? blend file size could become an issue maybe tho?
            Helpers.store_vertex_positions_attribute(obj)
            Helpers.store_split_normals_attribute(obj)

        for part, material in part_materials.items():
            obj = Helpers.GetCfgPart(part, lookup)
            if not obj:
                continue

            armature = obj.find_armature()
            ### Offset applying ##
            if armature:
                if subtype == 1 and attachment_bone_index == -1: # weapon
                    parent_armature = armature
                    parent_armature.name = f"{globals.Name} Main Armature"

                armature.location += mathutils.Vector(location)
                armature.rotation_mode = 'QUATERNION'
                armature.rotation_quaternion = quat @ obj.rotation_quaternion
            else:
                obj.location += mathutils.Vector(location)
                obj.rotation_mode = 'QUATERNION'
                obj.rotation_quaternion = quat @ obj.rotation_quaternion
            ##################

            # Applies Child Of constraints to the attachment parts
            if subtype == 2 and parent_armature is not None: # weapon attachment
                unique_id = format(Helpers.fnv1_32(str(globals.Name)), "X") # Dont like this but quick fix for importing mutiple weapons that share attachments
                obj.name = f"{unique_id}_{part}"
                target_obj = armature if armature else obj
                if target_obj.users_collection:
                    parent_collection = target_obj.users_collection[0]

                    collection_name = f"{unique_id}_Attachment_{attachment_counter}"
                    attachment_collection = bpy.data.collections.get(collection_name)
                    if not attachment_collection:
                        attachment_collection = bpy.data.collections.new(collection_name)
                        parent_collection.children.link(attachment_collection)

                    hierarchy = [target_obj] + list(target_obj.children_recursive)
                    for o in hierarchy:
                        if attachment_collection not in o.users_collection:
                            attachment_collection.objects.link(o)

                        for col in list(o.users_collection):
                            if col != attachment_collection:
                                col.objects.unlink(o)

                bones = parent_armature.data.bones
                if 0 <= attachment_bone_index < len(bones):
                    bone_name = bones[attachment_bone_index].name
                else:
                    continue

                constraint = target_obj.constraints.new(type='CHILD_OF')            
                constraint.target = parent_armature
                constraint.subtarget = bone_name
                bpy.context.view_layer.update()
                constraint.set_inverse_pending = True

            if armature:
                break

# Shader Preset outputs that feed the same named inputs on the gear shader
gear_preset_sockets = [
    'Dye Color A', 'Dye Color B',
    'Wear Remap_A', 'Wear Remap_B',
    'Roughness Remap_A', 'Roughness Remap_B', 'Roughness Remap_C',
    'Detail Diffuse', 'Detail Normal', 'Detail Blends', 'Worn Detail Blends',
    'Iridescence, Fuzz, Transmission', 'Emission',
]

def assign_gear_shader(objects=None):
    if bpy.data.materials.get(f"D2GearShader") is None:
        addon_dir = os.path.dirname(__file__)
        full_path = os.path.join(addon_dir, "blends/D2GearShader.blend")
        # Load the node group
        with bpy.data.libraries.load(full_path) as (data_from, data_to):
            data_to.materials = ["D2GearShader", "D2ReticleShader"]
        bpy.data.materials.get(f"D2ReticleShader").use_fake_user = True
        bpy.data.materials.get(f"D2GearShader").use_fake_user = True

    if objects is None:
        objects = Helpers.GetCfgParts()
    material_data = {} # material json per material name, parts often share one
    for obj in objects:
        if not obj.material_slots:
            continue

        material_name = obj.material_slots[0].name
        if material_name not in material_data:
            json_path = os.path.join(globals.AssetsPath, f'Materials/{material_name}.json')
            if os.path.exists(json_path):
                with open(json_path, 'r') as f:
                    material_data[material_name] = json.load(f)
            else:
                Helpers.log(f"File {json_path} doesnt exist!")
                material_data[material_name] = None

        data = material_data[material_name]
        if data is None:
            continue

        # Assign gear shader
        # Kinda dumb way to check but it works

        CanAssign = obj.type == 'MESH' and (any("GEAR" in item for item in data["Scopes"]) if globals.Type == "API" else any("Gear" in item for item in data["Externs"])) 

        if CanAssign:
            bpy.context.view_layer.objects.active = obj
            
            for slot in obj.material_slots:  
                material_copy = bpy.data.materials.get(f"D2GearShader").copy()
                material_copy.name = f"{obj.name[:8]}"
                slot.material = material_copy
                nodes = slot.material.node_tree.nodes

                d_tex = Helpers.GetTexture(f'{obj.name[:8]}_albedo')
                if d_tex:
                    diffuse = bpy.data.images.get(d_tex)
                    diffuse.colorspace_settings.name = "sRGB"
                    nodes.get("Diffuse Texture").image = diffuse

                g_tex = Helpers.GetTexture(f'{obj.name[:8]}_gstack')
                if g_tex:
                    gstack = bpy.data.images.get(g_tex)
                    gstack.colorspace_settings.name = "Non-Color"
                    nodes.get("Gstack Texture").image = gstack

                n_tex = Helpers.GetTexture(f'{obj.name[:8]}_normal')
                if n_tex:
                    normal = bpy.data.images.get(n_tex)
                    normal.colorspace_settings.name = "Non-Color"
                    nodes.get("Normal Map").image = normal

                dye_tex = Helpers.GetTexture(f'{obj.name[:8]}_dyemap')
                if dye_tex:
                    dyemap = bpy.data.images.get(dye_tex)
                    dyemap.colorspace_settings.name = "Non-Color"
                    nodes.get("Dyemap Texture").image = dyemap
                else: # 5.2+: Empty dyemap causes incorrect dyes due to a white alpha channel instead of black on previous blender versions
                    nodes.remove(nodes.get("Dyemap Texture"))

                if os.path.exists(path=f'{globals.AssetsPath}/{globals.Cfg["MeshName"]}.py'):
                    if bpy.data.node_groups.get(f'{globals.Cfg["MeshName"]}') is None:
                        bpy.context.view_layer.objects.active = obj
                        bpy.ops.script.python_file_run(filepath=f'{globals.AssetsPath}/{globals.Cfg["MeshName"]}.py')
                    #     # Remove the unconnected shader from the material before assigning it
                    #     bpy.data.materials[slot.material.name].node_tree.nodes.remove(bpy.data.materials[slot.material.name].node_tree.nodes.get(f'{globals.Cfg["MeshName"]} Shader Preset'))
                    
                    links = slot.material.node_tree.links
                    preset = nodes.get("Shader Preset")
                    preset.node_tree = bpy.data.node_groups[f'{globals.Cfg["MeshName"]}']

                    dyemap_node = nodes.get("Dyemap Texture") # removed above when there's no dyemap
                    if dyemap_node:
                        links.new(dyemap_node.outputs[0], preset.inputs[0])
                        links.new(dyemap_node.outputs[1], preset.inputs[1])

                    main_shader = nodes.get("D2 PlayerGear Shader")
                    if main_shader:
                        for socket in gear_preset_sockets:
                            links.new(preset.outputs[socket], main_shader.inputs[socket])

    ######
    Helpers.dedupe_material_slots(objects) # Remove any duplicate materials that may have been created

# Fix up duplicate bones/vertex groups
def fix_dupe_bones():
    parts = Helpers.GetCfgParts()
    if not parts:
        return
    main_armature = parts[0].find_armature()
    if main_armature is None:
        return

    old_armature_name = main_armature.name # fbx actions are named after it
    main_armature.name = globals.Cfg["MeshName"]

    # Rename vertex weights if there are duplicates
    for obj in parts:
        if obj.type == 'MESH':
            vertex_groups = obj.vertex_groups
            for group in vertex_groups:
                if "." in group.name:
                    part = group.name.split(".")
                    if part[1].isnumeric():
                        group.name = group.name.split(".")[0]

    # Remove duplicate skeletons and parent everything to the main skeleton
    for obj in parts:
        obj_armature = obj.find_armature()
        if obj_armature and (obj_armature == main_armature):
            continue
        if obj_armature:
            bpy.data.objects.remove(obj_armature)

        # Parent part to the main skeleton
        obj.parent = main_armature
        for modifier in obj.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.object = main_armature

    rename_bones(main_armature, old_armature_name)

def rename_bones(armature_obj, old_armature_name):
    bpy.context.view_layer.objects.active = armature_obj
    bpy.ops.object.mode_set(mode='EDIT')
    armature = armature_obj.data
    renamed = {}
    for bone in list(armature.edit_bones): # copy, bones get removed while looping
        if "." in bone.name:
            part = bone.name.split(".")
            if part[1].isnumeric():
                Helpers.log(f'Deleted duplicate bone: {bone.name}')
                armature.edit_bones.remove(bone)
        elif(checkHex(bone.name)):
            old_name = bone.name
            if len(bone.name) == 7: # stupid stupid stupid stupid
                bone.name = bone.name + "0"
                
            bone.name = mapped_bone_name(bone.name) or bone.name
            if bone.name != old_name:
                renamed[old_name] = bone.name

    bpy.ops.object.mode_set(mode='OBJECT')
    rename_action_bones(armature_obj, old_armature_name, renamed)

def import_first_person_rig(self):
    path = os.path.join(globals.AssetsPath, f'{globals.Cfg["MeshName"]}_FirstPerson.fbx')
    if not os.path.isfile(path):
        return

    parent_collection = globals.ImportCollection or bpy.data.collections.get(str(globals.Name))
    if parent_collection is None:
        return

    collection = bpy.data.collections.new(f"{globals.Name} First Person")
    parent_collection.children.link(collection)

    layer_collection = find_layer_collection(bpy.context.view_layer.layer_collection, collection)
    previous_collection = bpy.context.view_layer.active_layer_collection

    if layer_collection:
        bpy.context.view_layer.active_layer_collection = layer_collection

    objects_before = set(bpy.data.objects)
    bpy.ops.object.select_all(action='DESELECT')

    imported = Helpers.ImportFBX(self, path)
    bpy.context.view_layer.active_layer_collection = previous_collection
    if not imported:
        return

    new_objects = [obj for obj in bpy.data.objects if obj not in objects_before]
    armature = next((obj for obj in new_objects if obj.type == 'ARMATURE'), None)
    meshes = [obj for obj in new_objects if obj.type == 'MESH']

    # same as the main parts
    bpy.ops.object.select_all(action='DESELECT')
    for obj in meshes:
        obj.select_set(True)

    if meshes:
        bpy.context.view_layer.objects.active = meshes[0]
        bpy.ops.object.transform_apply()

    bpy.ops.object.select_all(action='DESELECT')

    Helpers.dedupe_material_slots(meshes)

    # same shader as the main parts
    if self.use_import_materials and meshes:
        assign_gear_shader(meshes)

    if armature is None:
        return

    old_armature_name = armature.name
    armature.name = f'{globals.Cfg["MeshName"]} First Person'

    rename_bones(armature, old_armature_name)
    add_weapon_points(armature)

    import_animation_files(armature, f'{globals.Cfg["MeshName"]}_FirstPerson')

    Helpers.log(f"Imported first person rig {armature.name}")

def find_rig_bone(armature, name, game_head):
    names = [name]
    if len(name) == 7:
        names.append(name + "0")

    mapped = mapped_bone_name(name)
    if mapped:
        names.append(mapped)

    candidates = [bone for bone in armature.data.bones if any(bone.name == n or bone.name.startswith(n + ".") for n in names)]
    if not candidates:
        return None

    expected = game_head.length
    if expected < 1e-4:
        return candidates[0]

    def mismatch(bone):
        ratio = bone.head_local.length / expected
        return abs(ratio - 1) if ratio > 1e-6 else 1e9
    
    best = min(candidates, key=mismatch)
    return best

def add_weapon_points(armature):
    points = [p for p in globals.Cfg.get("WeaponPoints", []) if p.get("RigBone") and p.get("BindTranslation")]
    if not points:
        return

    from bpy_extras.io_utils import axis_conversion

    placed = [(p, find_rig_bone(armature, p["RigBone"], mathutils.Vector(p["RigBoneHead"]))) for p in points]
    placed = [(p, bone) for p, bone in placed if bone is not None]
    if not placed:
        Helpers.log("Weapon points: none of their bones are in the first person rig")
        return

    reference = [(mathutils.Vector(p["RigBoneHead"]), bone.head_local.copy()) for p, bone in placed]
    best = None

    for rotation in (axis_conversion(from_forward='-X', from_up='Z').to_3x3(), mathutils.Matrix.Identity(3)):
        scales = [head.length / (rotation @ game).length for game, head in reference if (rotation @ game).length > 1e-4]
        if not scales:
            continue
        scale = sum(scales) / len(scales)
        error = max((rotation @ game * scale - head).length for game, head in reference)
        if best is None or error < best[0]:
            best = (error, rotation, scale)

    if best is None:
        Helpers.log("Weapon points: couldnt work out the import's orientation")
        return

    error, rotation, scale = best

    previous = bpy.context.view_layer.objects.active
    bpy.context.view_layer.objects.active = armature
    bpy.ops.object.mode_set(mode='EDIT')
    
    edit_bones = armature.data.edit_bones

    for point, rig_bone in placed:
        name = f'Point_{point["Name"] or format(point["Hash"], "08X")}'
        if name in edit_bones:
            continue

        x, y, z, w = point["BindRotation"]
        orientation = rotation @ mathutils.Quaternion((w, x, y, z)).to_matrix()
        matrix = mathutils.Matrix.Translation(rotation @ mathutils.Vector(point["BindTranslation"]) * scale) @ orientation.to_4x4()

        edit_bone = edit_bones.new(name)
        edit_bone.head = (0, 0, 0)
        edit_bone.tail = (0, 0.05 * scale, 0)
        edit_bone.matrix = matrix
        edit_bone.parent = edit_bones.get(rig_bone.name)
        edit_bone.use_connect = False
        edit_bone.use_deform = False

    bpy.ops.object.mode_set(mode='OBJECT')
    if previous:
        bpy.context.view_layer.objects.active = previous

    Helpers.log(f"Added {len(placed)} weapon point bones")


def find_layer_collection(layer_collection, collection):
    if layer_collection.collection == collection:
        return layer_collection
    for child in layer_collection.children:
        found = find_layer_collection(child, collection)
        if found:
            return found
    return None

def rename_action_bones(armature_obj, old_armature_name, renamed):
    if not renamed:
        return

    actions = [action for action in bpy.data.actions if action.name.startswith(f"{old_armature_name}|")]
    if armature_obj.animation_data and armature_obj.animation_data.action and armature_obj.animation_data.action not in actions:
        actions.append(armature_obj.animation_data.action)

    if not actions:
        actions = list(bpy.data.actions)

    prefix = 'pose.bones["'
    for action in actions:
        for fcurve in action_fcurves(action):
            path = fcurve.data_path
            if not path.startswith(prefix):
                continue

            name, _, rest = path[len(prefix):].partition('"]')
            if name in renamed:
                fcurve.data_path = f'{prefix}{renamed[name]}"]{rest}'

        for group in action_groups(action):
            if group.name in renamed:
                group.name = renamed[group.name]


# Individual animations exported to /Animations/<fbx name>/ 
# Falls back to animations in the model fbx if the folder doesnt exist
def animation_folder(name):
    folder = os.path.join(globals.AssetsPath, "Animations", name)
    if os.path.isdir(folder) and any(f.lower().endswith(".fbx") for f in os.listdir(folder)):
        return folder
    
    return None


def renamed_bone_name(name):
    if "." in name:
        return name
    
    if checkHex(name):
        if len(name) == 7: # stupid stupid stupid stupid
            name = name + "0"
        return mapped_bone_name(name) or name
    
    return name


def armature_bone_name(name, bone_names):
    if name in bone_names:
        return name
    
    renamed = renamed_bone_name(name)
    return renamed if renamed in bone_names else name


def rename_fcurve_bones(action, bone_names):
    prefix = 'pose.bones["'
    for fcurve in action_fcurves(action):
        path = fcurve.data_path
        if not path.startswith(prefix):
            continue

        name, _, rest = path[len(prefix):].partition('"]')
        renamed = armature_bone_name(name, bone_names)
        if renamed != name:
            fcurve.data_path = f'{prefix}{renamed}"]{rest}'

    for group in action_groups(action):
        group.name = armature_bone_name(group.name, bone_names)


def import_animation_file(armature, path):
    objects_before = set(bpy.data.objects)
    actions_before = set(bpy.data.actions)

    bpy.ops.import_scene.fbx(filepath=path,
                            use_anim=True,
                            ignore_leaf_bones=False,
                            automatic_bone_orientation=True,
                            global_scale=100.0,
                            use_image_search=False,
                            use_manual_orientation=True,
                            axis_up='Z',
                            axis_forward='-X')

    new_objects = [o for o in bpy.data.objects if o not in objects_before]
    new_actions = [a for a in bpy.data.actions if a not in actions_before]
    armature_data = [o.data for o in new_objects if o.type == 'ARMATURE']

    bone_names = {bone.name for bone in armature.data.bones}
    for action in new_actions:
        rename_fcurve_bones(action, bone_names)

        parts = action.name.split("|")
        parts[0] = re.sub(r"\.\d{3}$", "", parts[0])

        action.name = "|".join(parts)
        action.use_fake_user = True 

    if new_actions and (armature.animation_data is None or armature.animation_data.action is None):
        armature.animation_data_create()
        armature.animation_data.action = new_actions[0]

        try:
            if getattr(armature.animation_data, "action_slot", None) is None and len(new_actions[0].slots):
                armature.animation_data.action_slot = new_actions[0].slots[0]
        except Exception as e:
            Helpers.log_debug(f'Couldnt assign the action slot: {e}')

    for obj in new_objects:
        bpy.data.objects.remove(obj, do_unlink=True)
        
    for data in armature_data:
        if data.users == 0:
            bpy.data.armatures.remove(data)

    return len(new_actions)


def import_animation_files(armature, name):
    folder = animation_folder(name)
    if folder is None:
        return False

    files = sorted(f for f in os.listdir(folder) if f.lower().endswith(".fbx"))
    Helpers.log(f'Importing {len(files)} animation files from {folder}')

    started = time.perf_counter()
    chunk_started = started
    imported = 0
    failed = 0
    for index, file in enumerate(files):
        try:
            imported += import_animation_file(armature, os.path.join(folder, file))
        except Exception as e:
            failed += 1
            Helpers.log(f'Failed to import animation {file}: {e}')

        if (index + 1) % 100 == 0:
            now = time.perf_counter()
            Helpers.log_debug(f'Animation files {index - 99}-{index} took {now - chunk_started:.1f}s')
            chunk_started = now

    total = time.perf_counter() - started
    Helpers.log(f'Imported {imported} animations from {len(files)} files in {total:.1f}s ({failed} failed)')
    return True



def action_channelbags(action):
    for layer in getattr(action, "layers", []):
        for strip in layer.strips:
            for channelbag in getattr(strip, "channelbags", []):
                yield channelbag


def action_fcurves(action):
    channelbags = list(action_channelbags(action))
    if channelbags:
        for channelbag in channelbags:
            yield from channelbag.fcurves
    elif hasattr(action, "fcurves"):
        yield from action.fcurves


def action_groups(action):
    channelbags = list(action_channelbags(action))
    if channelbags:
        for channelbag in channelbags:
            yield from channelbag.groups
    elif hasattr(action, "groups"):
        yield from action.groups


def mapped_bone_name(name):
    if not name or not checkHex(name):
        return None
    if len(name) == 7:
        name = name + "0"
    key = str(int.from_bytes(bytes.fromhex(name), byteorder= "little" if globals.Game == globals.TigerGame.DESTINY else "big"))
    return name_mappings.get(key)


def checkHex(s):
    for ch in s:
        if ((ch < '0' or ch > '9') and
            (ch < 'A' or ch > 'F')):
            return False
    return True

name_mappings = {
    #Player
    "68516489": "ForeArm.L",
    "162487657": "Thigh.L",
    "238325804": "Ring_2.R",
    "238325805": "Ring_3.R",
    "238325807": "Ring_1.R",
    "262875985": "Index_1.L",
    "262875986": "Index_2.L",
    "262875987": "Index_3.L",
    "280710669": "Neck_1",
    "280710670": "Neck_2",
    "375707561": "Clav.R",
    "458076469": "Calf.L",
    "523186112": "Pinky_3.R",
    "523186113": "Pinky_2.R",
    "523186114": "Pinky_1.R",
    "542709204": "Eye.R",
    "839315438": "Upper_Eyelid.L",
    "847516523": "Toe.R",
    "976064003": "Clav.L",
    "988249757": "Toe.L",
    "1061868683": "Calf.R",
    "1087804030": "Head",
    "1101907617": "Upper_Lip_Corner.L",
    "1287540002": "Eye.L",
    "1348403735": "UpperArm.R",
    "1462169378": "Lower_Lip_Corner.R",
    "1565559567": "Foot.L",
    "1575008697": "Foot.R",
    "1741390732": "Hand.L",
    "1857732807": "Pelvis",
    "2072385340": "Pinky_1.L",
    "2072385342": "Pinky_3.L",
    "2072385343": "Pinky_2.L",
    "2133354418": "Shoulder_Twist_Fixup.R",
    "2137193665": "Brow_1.L",
    "2362576799": "Thigh.R",
    "2384109844": "Lower_Lip_Corner.L",
    "2453682432": "Thumb_2.R",
    "2453682433": "Thumb_3.R",
    "2453682435": "Thumb_1.R",
    "2527141216": "Middle_3.R",
    "2527141217": "Middle_2.R",
    "2527141218": "Middle_1.R",
    "2592422609": "Ring_1.L",
    "2592422610": "Ring_2.L",
    "2592422611": "Ring_3.L",
    "2608135088": "Middle_1.L",
    "2608135090": "Middle_3.L",
    "2608135091": "Middle_2.L",
    "2666588544": "Utility",
    "2720736209": "UpperArm.L",
    "2728809121": "Spine_1",
    "2728809122": "Spine_2",
    "2728809123": "Spine_3",
    "2996271826": "Jaw",
    "3184076039": "Upper_Lip_Corner.R",
    "3399990467": "Grip.L",
    "3441260707": "ForeArm.R",
    "3470599597": "Wrist_Twist_Fixup.R",
    "3597451020": "Upper_Eyelid.R",
    "3848821786": "Pedestal",
    "3886930732": "Shoulder_Twist_Fixup.L",
    "3932921310": "Hand.R",
    "3940624003": "Wrist_Twist_Fixup.L",
    "4014713625": "Grip.R",
    "4056396384": "Index_2.R",
    "4056396385": "Index_3.R",
    "4056396387": "Index_1.R",
    "4107497571": "Brow_1.R",
    "4256326025": "Thumb_1.L",
    "4256326026": "Thumb_2.L",
    "4256326027": "Thumb_3.L",

    #Hand Cannon
    "670643234": "Hammer",
    "179750274": "Magazine",
    "3172630974": "Cylinder",
    "1065563964": "CraneExtend",
    "1065563967": "CraneRotate",
    "2801973004": "Trigger",

    #Bows
    "152950191": "LongLowerTip",
    "3277629381": "RecurveLowerTip",
    "1450310728": "CompoundLowerOuterCam",
    "569756239": "CompoundLowerOuterString",
    "2233234667": "RecurveLowerLimb",
    "21914261": "LongLowerLimb",
    "886208418": "CompoundLowerOuterLimb",
    "634921014": "CompoundLowerInnerLimb",
    "1211875009": "CompoundLowerInnerCam",
    "2501296090": "CompoundLowerInnerString",
    "3289385034": "Pedestal",
    "2602623454": "LowerString",
    "1924163835": "Arrow",
    "190434716": "Draw",
    "263086803": "UpperString",
    "3159705457": "CompoundUpperInnerLimb",
    "3121359236": "CompoundUpperInnerCam",
    "3221991651": "CompoundUpperInnerString",
    "3640763343": "CompoundUpperOuterLimb",
    "2142955286": "LongUpperLimb",
    "4042000504": "RecurveUpperLimb",
    "3876678289": "CompoundUpperOuterCam",
    "3755358794": "CompoundUpperOuterString",
    "171139942": "RecurveUpperTip",
    "705518836": "LongUpperTip",

    #Heavy GL
    "3885002795": "Sight",
    "4265614694": "CylinderLock",
    "1965908788": "Barrel",
    "946255672": "Cylinder",

    #Linear FR
    "2364075346": "Magazine",
    "2876281604": "Clamp.B",
    "4069453615": "Clamp.F",

    #Light GL
    "179750274": "Magazine",
    "1965908788": "Barrel",
    "3885002795": "Sight",

    #Machine Gun
    "3802038685": "Magazine",
    "1967105434": "ChargingHandle",
    "2427246326": "CoverLatch",
    "1965908788": "Barrel",
    "2665672028": "Cover",
    "4198891668": "Bullet1",
    "4198891671": "Bullet2",
    "4198891670": "Bullet3",
    "4198891665": "Bullet4",
    "4198891664": "Bullet5",
    "4198891667": "Bullet6",
    "4198891666": "Bullet7",
    "4198891677": "Bullet8",
    "4198891676": "Bullet9",

    #Tube Launcher
    "1384189948": "LockingRing_1",
    "179750274": "Magazine",
    "1480745610": "Clip",
    "125467058": "LockingRing_2",

    #Mag Launcher
    "179750274": "Magazine",
    "856221388": "Chamber",
    "1965908788": "Barrel",
    "4228944116": "Grip",
    "2905212365": "MagCover_1",
    "3080347657": "MagCover_2",

    #Sparrow
    "2523032141": "Front",
    "2998140119": "Ski",
    "369029301": "Body",
    "3566855300": "Fin.R",
    "4139241506": "Fin.L",
    "667083509": "Pedal.R",
    "3740636964": "Tail.R",
    "2500435051": "Pedal.L",
    "1397456654": "Tail.L",

    #Ghost
    "97501788": "Front_Top",
    "2363360285": "Front_Left",
    "641560660": "Front_Bottom",
    "3312104123": "Front_Right",
    "1721440923": "Back_Top",
    "3746015210": "Back_Right",
    "3352605736": "Back_Left",
    "1862604637": "Back_Bottom",
    "607800139": "Front_Rotation",
    "3612653654": "Back_Rotation",
    "970243631": "Core"
}