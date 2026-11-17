import bpy
import os
import glob
import mathutils
import json
import gc
import math
import re

from . import destiny_importer as globals
from . import helper_functions as Helpers

def ImportFBX(self, modelPath, force_animations=False):
    if os.path.isfile(modelPath):
        Helpers.log_debug(f'Importing FBX {modelPath}')
        before = set(bpy.data.objects)
        bpy.ops.import_scene.fbx(filepath=modelPath,
                                use_anim=self.import_animations or force_animations,
                                use_custom_normals= not any(x in globals.Type for x in ['Decorators', 'SpeedTrees']), 
                                ignore_leaf_bones=False, 
                                automatic_bone_orientation=True,
                                global_scale=100.0, 
                                use_image_search = False,
                                use_manual_orientation=True, 
                                axis_up='Z', 
                                axis_forward='-X')# force_connect_children=True)

        DisconnectBones([o for o in bpy.data.objects if o not in before])

        #add_to_collection(globals.Name) 
        return True
    else:
        Helpers.log(f"Could not find FBX: {modelPath}")
        return False

def ImportCombinedFBX(self, modelPath):
    before = set(bpy.data.objects)
    before_names = {obj.name for obj in before}
    if not ImportFBX(self, modelPath):
        return False

    removed = 0
    for obj in [o for o in bpy.data.objects if o not in before]:
        base = StripNameSuffix(obj.name)
        if base != obj.name and base in before_names:
            bpy.data.objects.remove(obj, do_unlink=True)
            removed += 1
    if removed:
        Helpers.log_debug(f'Removed {removed} objects already imported from another map')
    return True

def ShowMessageBox(message = "", title = "Message Box", icon = 'INFO'):
    def draw(self, context):
        self.layout.label(text=message)
    bpy.context.window_manager.popup_menu(draw, title = title, icon = icon)

def Is_Map(ExportType):
    return "Map" in ExportType

def Is_Gear(ExportType):
    return "API" in ExportType or "D1API" in ExportType

def Is_Cinematic(ExportType):
    return ExportType == "Cinematic"

def Is_Anim(ExportType):
    return "Emote" in ExportType

def DisconnectBones(armatures):
    armatures = [a for a in armatures if a.type == 'ARMATURE' and any(b.use_connect for b in a.data.bones)]
    if not armatures:
        return

    view_layer = bpy.context.view_layer
    previous = view_layer.objects.active
    previous_mode = previous.mode if previous else 'OBJECT'

    if previous and previous.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    try:
        for armature in armatures:
            view_layer.objects.active = armature
            bpy.ops.object.mode_set(mode='EDIT')
            for edit_bone in armature.data.edit_bones:
                edit_bone.use_connect = False

            bpy.ops.object.mode_set(mode='OBJECT')
    finally:
        if bpy.context.object and bpy.context.object.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
            
        view_layer.objects.active = previous
        if previous and previous_mode != 'OBJECT':
            bpy.ops.object.mode_set(mode=previous_mode)

def add_to_collection(name):
    # List of object references
    objs = GetCfgParts()
    # Set target collection to a known collection 
    coll_target = bpy.context.scene.collection.children.get(str(name))
    # If target found and object list not empty
    if coll_target and objs:
        # Loop through all objects
        for ob in objs:
            # Loop through all collections the obj is linked to
            for coll in ob.users_collection:
                # Unlink the object
                coll.objects.unlink(ob)
            # Link each object to the target collection
            coll_target.objects.link(ob)

def StripNameSuffix(name):
    return re.sub(r'\.\d{3,}$', '', name)

def CollectionHasContent(name):
    # an empty collection (a failed or cancelled earlier import) doesn't count as imported
    collection = bpy.data.collections.get(name)
    return collection is not None and (len(collection.objects) > 0 or len(collection.children) > 0)

def GetImportCollection():
    globals.ImportCollection = None
    name = str(globals.Name)
    parent_name = globals.Cfg.get("Parent")
    if parent_name is None:
        collection = bpy.data.collections.get(name)
        if collection is None:
            collection = bpy.data.collections.new(name)
            bpy.context.scene.collection.children.link(collection)
        elif len(collection.objects) > 0:
            return None
    else:
        parent = GetParentCollection(parent_name)
        if any(StripNameSuffix(child.name) == name for child in parent.children):
            return None
        collection = bpy.data.collections.new(name)
        parent.children.link(collection)

    globals.ImportCollection = collection
    return collection

def GetParentCollection(name):
    collection = bpy.data.collections.get(name)
    if collection is None:
        collection = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(collection)
    return collection

def FindLayerCollection(layer_collection, collection):
    if layer_collection.collection == collection:
        return layer_collection
    for child in layer_collection.children:
        found = FindLayerCollection(child, collection)
        if found:
            return found
    return None

def GetPartObjectLookup():
    if Is_Map(globals.ExportType) or globals.ImportCollection is None:
        return None
    
    lookup = {}
    for obj in globals.ImportCollection.objects:
        lookup.setdefault(StripNameSuffix(obj.name), obj)
    return lookup

def GetCfgPart(part, lookup=None):
    if lookup is None:
        return bpy.data.objects.get(part)
    return lookup.get(part)

def GetCfgParts():
    Parts = []
    lookup = GetPartObjectLookup()
    for name, mesh in globals.Cfg["Parts"].items():
        # New format
        if "PartMaterials" in mesh:
            part_materials = mesh["PartMaterials"]
        else: # Old format
            part_materials = mesh

        for part, material in part_materials.items():
            obj = GetCfgPart(part, lookup)
            if not obj:
                continue
            Parts.append(obj)
    return Parts

pending_attachments = []

def queue_attachment():
    bone_name = globals.Cfg.get("AttachmentBone")
    bone_index = next((mesh["AttachmentBoneIndex"] for mesh in globals.Cfg["Parts"].values() if "AttachmentBoneIndex" in mesh), -1)
    if bone_name is None and bone_index == -1:
        return

    child_collection = globals.ImportCollection
    parent_collection = bpy.data.collections.get(globals.Cfg["Parent"])
    if child_collection is None or parent_collection is None:
        return
    pending_attachments.append((child_collection, parent_collection, bone_name, bone_index))

def apply_attachments():
    for child_collection, parent_collection, bone_name, bone_index in pending_attachments:
        child_name = child_collection.name
        parent_name = parent_collection.name

        # only the parent's own objects, its collection also holds the children (and their armatures)
        armatures = [obj for obj in parent_collection.objects if obj.type == 'ARMATURE']
        parent_armature = next((obj for obj in armatures if obj.name == parent_name), armatures[0] if armatures else None)
        if parent_armature is None:
            log(f"Could not attach {child_name}, {parent_name} has no armature (import its parent cfg as well)")
            continue

        bones = parent_armature.data.bones
        bone = bones.get(bone_name) if bone_name else None
        if bone is None and bone_name:
            bone = bones.get(globals.mapped_bone_name(bone_name) or "")
        if bone is None and 0 <= bone_index < len(bones):
            bone = bones[bone_index]
        if bone is None:
            log(f"Could not attach {child_name}, bone {bone_name} ({bone_index}) not found on {parent_armature.name}")
            continue

        # inverse keeps the objects where they are now, they then follow the bone from there
        bone_matrix = parent_armature.matrix_world @ bone.matrix_local
        for obj in child_collection.all_objects:
            if obj.parent is not None or obj.constraints.get("Attachment"): # children follow their parent (meshes on an armature)
                continue

            constraint = obj.constraints.new(type='CHILD_OF')
            constraint.name = "Attachment"
            constraint.target = parent_armature
            constraint.subtarget = bone.name
            constraint.inverse_matrix = bone_matrix.inverted()

        log(f"Attached {child_name} to {parent_armature.name}:{bone.name}")

    pending_attachments.clear()

image_extensions = ['.dds', '.tga', '.jpg', '.jpeg', '.png', '.bmp', '.gif', '.tiff', '.webp']
texture_dir_cache = {} # textures dir -> {lowercase name: filename}, cleared on every import

def GetTextureLookup(textures_dir):
    lookup = texture_dir_cache.get(textures_dir)
    if lookup is not None:
        return lookup

    # scan the folder once instead of globbing every extension per texture
    lookup = {}
    priority = {}
    if os.path.isdir(textures_dir):
        for entry in os.scandir(textures_dir):
            stem, ext = os.path.splitext(entry.name)
            ext = ext.lower()
            if ext not in image_extensions:
                continue
            key = stem.lower()
            rank = image_extensions.index(ext)
            if key not in lookup or rank < priority[key]:
                lookup[key] = entry.name
                priority[key] = rank
    texture_dir_cache[textures_dir] = lookup
    return lookup

def GetTexture(image_name):
    textures_dir = os.path.join(globals.AssetsPath, "Textures")
    filename = GetTextureLookup(textures_dir).get(image_name.lower())
    if filename is None:
        return None

    if bpy.data.images.get(filename) is None:
        bpy.data.images.load(os.path.join(textures_dir, filename), check_existing=True)
    return filename

def dedupe_material_slots(objects):
    # Point slots using a duplicate "name.001" material back to the original
    materials = bpy.data.materials
    for obj in objects:
        for slt in obj.material_slots:
            part = slt.name.rpartition('.')
            if part[2].isnumeric() and part[0] in materials:
                slt.material = materials.get(part[0])

def cleanup():
    Helpers.log(f"Cleaning up...")
    # if Is_Map(globals.Type):
    #     for obj in GetCfgParts():
    #         skele = obj.find_armature()
    #         if(skele):
    #             bpy.data.objects.remove(skele)
    #         bpy.data.objects.remove(obj)
    gc.collect()
    bpy.ops.outliner.orphans_purge(do_recursive = True)
    Helpers.log("Done cleaning up!")

def duplicate_armature_with_children(armature, collection):
    new_armature = armature.copy()
    collection.objects.link(new_armature)
    for child in armature.children:
        # copies aren't in any collection yet, so linking once is enough
        new_child = child.copy()
        collection.objects.link(new_child)
        new_child.parent = new_armature
        for modifier in new_child.modifiers:
            if modifier.type == 'ARMATURE':
                modifier.object = new_armature

    return new_armature

def move_from_temp(obj, collection, temp_collection):
    """Use an Import_Temp source object as an instance itself instead of copying it one last time."""
    collection.objects.link(obj)
    if obj.name in temp_collection.objects:
        temp_collection.objects.unlink(obj)

def set_instance_transform(obj, instance):
    quat = mathutils.Quaternion([instance["Rotation"][3], instance["Rotation"][0], instance["Rotation"][1], instance["Rotation"][2]])
    if globals.Type == "Terrain":
        quat = mathutils.Quaternion([1,0,0,0])

    obj.location = instance["Translation"]
    obj.rotation_mode = 'QUATERNION'
    obj.rotation_quaternion = quat
    obj.scale = instance["Scale"]

# Map meshes used by more than one placement can be instanced as a collection, one empty per placement
# instead of a copy of every part. The source collections live in an excluded "Instance Sources" collection.
instance_source_collections = {} # mesh -> its source collection, cleared on every import
# How many map cfgs still need a mesh's Import_Temp sources, the last one can take the sources instead of copying them
mesh_uses_left = {}

def GetInstanceSourcesRoot():
    root = bpy.data.collections.get("Instance Sources")
    if root is None:
        root = bpy.data.collections.new("Instance Sources")
        bpy.context.scene.collection.children.link(root)
        layer_collection = FindLayerCollection(bpy.context.view_layer.layer_collection, root)
        if layer_collection:
            layer_collection.exclude = True # sources sit at the origin, only the instances should show
    return root

def GetInstanceSourceCollection(mesh, sources):
    collection = instance_source_collections.get(mesh)
    if collection is not None:
        return collection

    collection = bpy.data.collections.new(mesh)
    GetInstanceSourcesRoot().children.link(collection)

    added = set()
    for source in sources:
        armature = source.find_armature()
        hierarchy = [armature] + list(armature.children) if armature else [source]
        for obj in hierarchy:
            if obj in added:
                continue
            added.add(obj)
            # stays in Import_Temp too until that's removed, other cfgs may still look the sources up there
            collection.objects.link(obj)
            # the empty gets the placement, so a root object sits at the collection origin
            if obj.parent is None:
                obj.location = (0, 0, 0)
                obj.rotation_mode = 'QUATERNION'
                obj.rotation_quaternion = (1, 0, 0, 0)
                obj.scale = (1, 1, 1)

    instance_source_collections[mesh] = collection
    return collection

def instance_as_collection(mesh, sources, instances, no_shadows):
    source_collection = GetInstanceSourceCollection(mesh, sources)
    target_collection = bpy.context.collection
    for instance in instances:
        empty = bpy.data.objects.new(mesh, None)
        empty.instance_type = 'COLLECTION'
        empty.instance_collection = source_collection
        if no_shadows:
            empty.visible_shadow = False
        target_collection.objects.link(empty)
        set_instance_transform(empty, instance)

def CombineMeshes():
    try:
        Helpers.log(f'Combing meshes for {globals.Cfg["MeshName"]}...')
        lookup = GetPartObjectLookup()
        for name, mesh in globals.Cfg["Parts"].items():
            # New format
            if "PartMaterials" in mesh:
                part_materials = mesh["PartMaterials"]
            else: # Old format
                part_materials = mesh

            bpy.ops.object.select_all(action='DESELECT')
            #Helpers.log(f"Combining meshes for '{name}':")

            first_obj = None  # Track the first valid object to set as active
            objects_to_join = []

            for part, material in part_materials.items():
                obj = GetCfgPart(part, lookup)
                if not obj:
                    continue
                objects_to_join.append(obj)
                if first_obj is None:
                    first_obj = obj

            # Ensure there's at least one object to join
            if not first_obj or len(objects_to_join) < 2:
                continue

            # Set the first object as active
            bpy.context.view_layer.objects.active = first_obj

            # Select all objects for joining
            for obj in objects_to_join:
                obj.select_set(True)

            # Ensure we're in Object mode before joining
            bpy.ops.object.mode_set(mode='OBJECT')

            # Perform the join operation
            bpy.ops.object.join()

            # Deselect all after joining
            bpy.ops.object.select_all(action='DESELECT')
    except Exception as error:
        Helpers.log(f'CombineMeshes: {globals.Cfg["MeshName"]}: {error}')

loaded_cfgs = {} # path -> cfg, both import passes read every cfg, cleared on every import

def load_cfg(file_path):
    """Load and return the configuration from a file."""
    cfg = loaded_cfgs.get(file_path)
    if cfg is None:
        with open(file_path, 'r') as f:
            cfg = json.load(f)
        loaded_cfgs[file_path] = cfg
    return cfg

def prepare_and_process_map(self, sorted_files):
    """Prepare and process files for map import."""
    skipped = set()
    queued_names = set()
    for file, size in sorted_files:
        # Skip files based on conditions
        if file.name == "":
            continue

        Helpers.log(f"File: {file.name}")
        Helpers.log(f"Name: {file.name[:-9]}")
        Helpers.log(f"Path: {globals.FilePath}")
        Helpers.log(f"Size: {size} bytes")

        # Load configuration
        cfg = load_cfg(os.path.join(globals.FilePath, file.name))
        if "ExportType" not in cfg:
            raise ImportError("You are trying to import an old cfg file. Only exports from Charm v2.5.0 or higher are supported on this version!")

        set_cfg_globals(cfg, log_info=True)

        if Is_Map(globals.ExportType):
            name = str(globals.Name)
            if name in queued_names or CollectionHasContent(name):
                Helpers.log(f"Collection {name} already exists, skipping...")
                skipped.add(file.name)
                continue
            queued_names.add(name)

        # Prepare map import first
        globals.PrepareMapImport(self, file)

    return skipped

def set_cfg_globals(cfg, log_info=False):
    """Point the importer globals at this cfg, both import passes need the same Game and AssetsPath."""
    globals.Cfg = cfg
    if "Game" in cfg:
        globals.Game = globals.TigerGame(cfg["Game"])
        if log_info:
            Helpers.log(f"Game: {globals.Game}")
    elif log_info:
        Helpers.log("'Game' property not found in cfg file. Update your Charm or MIDA!")

    globals.Name = cfg["MeshName"]
    globals.Type = cfg["Type"]
    globals.ExportType = cfg["ExportType"]

    if cfg.get("UnifiedAssets") == True and globals.ExportType == "Map":
        globals.AssetsPath = cfg["AssetsPath"]
    else:
        globals.AssetsPath = globals.FilePath

    if log_info:
        Helpers.log(f"AssetsPath: {globals.AssetsPath}")

def process_instancing(self, sorted_files, skipped=()):
    """Process the instancing logic after importing models."""
    for file, size in sorted_files:
        # Skip files based on conditions
        if file.name == "" or file.name in skipped:
            continue

        set_cfg_globals(load_cfg(os.path.join(globals.FilePath, file.name)))

        # Handle instancing for the map or model
        globals.DoImport(self)

def instance_mesh(self, mesh, instances):
    """Handles the instancing and transformation of meshes."""
    mesh_entry = globals.Cfg["Parts"][mesh]
    # New format
    if "PartMaterials" in mesh_entry:
        part_materials = mesh_entry["PartMaterials"]
    else: # Old format
        part_materials = mesh_entry

    temp_collection = bpy.data.collections.get("Import_Temp")
    sources = [obj for obj in (temp_collection.objects.get(part) for part in part_materials) if obj is not None]

    # this is the last map cfg using these sources, the last placement can take them instead of a copy
    mesh_uses_left[mesh] = mesh_uses_left.get(mesh, 0) - 1
    reuse_sources = mesh_uses_left[mesh] <= 0 and mesh not in instance_source_collections

    no_shadows = any(x in globals.Type for x in ['Decorators', 'SkyObjects', 'WaterDecals', 'RoadDecals'])
    if(len(instances) > 10000):
        Helpers.log(f"{mesh} has {len(instances)} instances!!")

    if self.use_geo_node_instancing and any(x in globals.Type for x in ['Decorators', 'Statics']):
        Helpers.log_debug(f"Using Geometry Node instancing for {mesh}")
        for source in sources:
            if no_shadows:
                source.visible_shadow = False
            create_geometry_nodes_instancer(source, instances)
        return

    if self.use_collection_instancing and len(instances) > 1 and globals.Type != "Terrain":
        for source in sources:
            if no_shadows:
                source.visible_shadow = False
        instance_as_collection(mesh, sources, instances, no_shadows)
        return

    target_collection = bpy.context.collection
    last = len(instances) - 1
    for source in sources:
        if no_shadows:
            source.visible_shadow = False

        # Handle armature duplication for skeleton-based meshes, the copy brings all of its parts along
        armature = source.find_armature()
        for i, instance in enumerate(instances):
            if armature:
                if i == last and reuse_sources:
                    obj = armature
                    for o in [armature] + list(armature.children):
                        move_from_temp(o, target_collection, temp_collection)
                else:
                    obj = duplicate_armature_with_children(armature, target_collection)
            elif i == last and reuse_sources:
                obj = source
                move_from_temp(source, target_collection, temp_collection)
            else:
                obj = source.copy()
                target_collection.objects.link(obj)

            set_instance_transform(obj, instance)

        if armature:
            break

def create_geometry_nodes_instancer(source_obj, instances):
    # Need to reset original obj transforms first
    quat = mathutils.Euler((0, 0, 0), 'XYZ')
    source_obj.scale = [1,1,1]
    source_obj.rotation_mode = 'XYZ'
    source_obj.rotation_euler = quat

    name = source_obj.name
    mesh = bpy.data.meshes.new(name + "_Points")
    mesh.vertices.add(len(instances))
    mesh.vertices.foreach_set("co", [c for inst in instances for c in inst["Translation"]])
    mesh.update()

    rot_attr = mesh.attributes.new(
        name="instance_rotation",
        type='FLOAT_VECTOR',
        domain='POINT'
    )

    scale_attr = mesh.attributes.new(
        name="instance_scale",
        type='FLOAT_VECTOR',
        domain='POINT'
    )

    rotations = []
    for inst in instances:
        quat = mathutils.Quaternion([inst["Rotation"][3], inst["Rotation"][0], inst["Rotation"][1], inst["Rotation"][2]])
        rotations.extend(quat.to_euler("XYZ"))
    rot_attr.data.foreach_set("vector", rotations)
    scale_attr.data.foreach_set("vector", [c for inst in instances for c in inst["Scale"]])

    points_obj = bpy.data.objects.new(name + "_PointsObj", mesh)
    points_obj.data.materials.append(source_obj.data.materials[0])
    bpy.context.collection.objects.link(points_obj)

    # camera culling setup only works on blender 5.0+, and should only be used for decorators
    if bpy.app.version < (5, 0, 0) or any(x in globals.Type for x in ['Statics']):
        create_geometry_nodes_instancer_blender4(mesh, points_obj, source_obj, instances)
    else:
        node_group = bpy.data.node_groups.get("InstancerGeoNodes")
        if node_group is None:
            addon_dir = os.path.dirname(__file__)
            full_path = os.path.join(addon_dir, "blends/Instancer.blend")
            with bpy.data.libraries.load(full_path) as (data_from, data_to):
                data_to.node_groups = ["InstancerGeoNodes"]
            bpy.data.node_groups.get(f"InstancerGeoNodes").use_fake_user = True
            node_group = bpy.data.node_groups.get("InstancerGeoNodes")

        unique_group = node_group.copy()
        unique_group.name = f"Instancer_{name}"

        modifier = points_obj.modifiers.new("GeometryNodes", "NODES")
        modifier.node_group = unique_group

        nodes = unique_group.nodes
        instancer = nodes.get("Instancer")
        instancer.inputs["Object"].default_value = source_obj

def create_geometry_nodes_instancer_blender4(mesh, points_obj, source_obj, instances):
    name = source_obj.name
    modifier = points_obj.modifiers.new("GeometryNodes", "NODES")
    node_group = bpy.data.node_groups.new(name + "_NodeTree", "GeometryNodeTree")
    modifier.node_group = node_group

    nodes = node_group.nodes
    links = node_group.links
    nodes.clear()

    node_group.interface.new_socket(
        name="Geometry",
        in_out='INPUT',
        socket_type="NodeSocketGeometry"
    )

    node_group.interface.new_socket(
        name="Geometry",
        in_out='OUTPUT',
        socket_type="NodeSocketGeometry"
    )

    node_group.interface_update(bpy.context)

    group_input = nodes.new("NodeGroupInput")
    group_output = nodes.new("NodeGroupOutput")

    instance_on_points = nodes.new("GeometryNodeInstanceOnPoints")
    object_info = nodes.new("GeometryNodeObjectInfo")

    rot_attr_node = nodes.new("GeometryNodeInputNamedAttribute")
    rot_attr_node.data_type = 'FLOAT_VECTOR'
    rot_attr_node.inputs["Name"].default_value = "instance_rotation"

    scale_attr_node = nodes.new("GeometryNodeInputNamedAttribute")
    scale_attr_node.data_type = 'FLOAT_VECTOR'
    scale_attr_node.inputs["Name"].default_value = "instance_scale"

    object_info.inputs["Object"].default_value = source_obj
    object_info.transform_space = 'RELATIVE'

    links.new(group_input.outputs["Geometry"], instance_on_points.inputs["Points"])
    links.new(object_info.outputs["Geometry"], instance_on_points.inputs["Instance"])
    links.new(rot_attr_node.outputs["Attribute"], instance_on_points.inputs["Rotation"])
    links.new(scale_attr_node.outputs["Attribute"], instance_on_points.inputs["Scale"])
    links.new(instance_on_points.outputs["Instances"], group_output.inputs["Geometry"])

    return points_obj

def store_split_normals_attribute(
    object=None,
	attr_name="raw_vertex_norm",
    flag_attr_name="has_raw_norm"):

    if object is None:
        log("No object passed? This shouldn't happen.")
        return

    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    mesh = object.data
    if attr_name in mesh.attributes:
        attr = mesh.attributes[attr_name]
    else:
        attr = mesh.attributes.new(
            name=attr_name,
            type='FLOAT_VECTOR',
            domain='CORNER'
        )

    if flag_attr_name in mesh.attributes:
        flag_attr = mesh.attributes[flag_attr_name]
    else:
        flag_attr = mesh.attributes.new(
            name=flag_attr_name,
            type='FLOAT_VECTOR',
            domain='CORNER'
        )

    normals = [0.0] * (len(mesh.loops) * 3)
    if hasattr(mesh, "corner_normals"): # 4.1+
        mesh.corner_normals.foreach_get("vector", normals)
    else:
        mesh.loops.foreach_get("normal", normals)
    attr.data.foreach_set("vector", normals)
    flag_attr.data.foreach_set("vector", [1.0] * len(normals))

def store_vertex_positions_attribute(
    object=None,
    attr_name="raw_vertex_pos",
    flag_attr_name="has_raw_pos"):

    if object is None:
        log("No object passed? This shouldn't happen.")
        return

    if bpy.context.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')

    mesh = object.data
    if attr_name in mesh.attributes:
        attr = mesh.attributes[attr_name]
    else:
        attr = mesh.attributes.new(
            name=attr_name,
            type='FLOAT_VECTOR',
            domain='POINT'
        )

    if flag_attr_name in mesh.attributes:
        flag_attr = mesh.attributes[flag_attr_name]
    else:
        flag_attr = mesh.attributes.new(
            name=flag_attr_name,
            type='FLOAT_VECTOR',
            domain='POINT'
        )

    positions = [0.0] * (len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", positions)
    attr.data.foreach_set("vector", positions)
    flag_attr.data.foreach_set("vector", [1.0] * len(positions))

def log(string):
    print(f"[Tiger Importer]: {string}")

def log_debug(string):
    if globals.print_debug_logs:
        print(f"[Tiger Importer (Debug)]: {string}")

def fnv1_32(data: str) -> int:
    FNV_PRIME = 0x01000193
    OFFSET_BASIS = 0x811C9DC5

    hash_ = OFFSET_BASIS
    for b in data.encode("utf-8"):
        hash_ = (hash_ * FNV_PRIME) & 0xffffffff
        hash_ ^= b
    return hash_
               