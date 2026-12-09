from . import bl_info # not .__init__, that loads __init__.py a second time as its own module
import bpy
from bpy.props import *
import json
import os
import requests
import json
import time
import threading

from .helper_functions import *
from .materials import *
from .lights import *
from .api import *
from .decals import *
from .cinematics import setup_cinematic
from .bytecode import raw_bytecode_materials, time_cb0_groups, failed_bytecode_materials, add_time_modifiers

# ImportHelper is a helper class, defines filename and
# invoke() function which calls the file selector.
from bpy_extras.io_utils import ImportHelper
from bpy.props import StringProperty, BoolProperty, EnumProperty, CollectionProperty, FloatProperty
from bpy.types import Operator
from enum import Enum
from multiprocessing import Process, cpu_count

class TigerGame(Enum):
    DESTINY = 0
    MARATHON = 1

# Globals for cfg related stuff
Cfg = None
FilePath = None
AssetsPath = None
Name = None
Type = "Statics"
ExportType = "Map" # Default
Game = TigerGame.DESTINY
ImportCollection = None # collection of the current non-map import
print_debug_logs = False 
ImportMaterialCBuffers = False

# Yes I shamelessly let chaptgpt help me redo a lot of this
# Fuck blender python, its awful in my very personal opinion

class ImportDestinyCfg(Operator, ImportHelper):
    bl_idname = "destiny.importer"        # Unique identifier for buttons and menu items to reference.
    bl_label = "Import .cfg"         # Display name in the interface.
    bl_options = {'UNDO', 'PRESET'}
    
    @classmethod
    def poll(self, context):
        return context.mode == 'OBJECT'

    ##--------SETTINGS--------##
    # ImportHelper mixin class uses this
    filename_ext = ".cfg"

    filter_glob: StringProperty(
            default="*.cfg;",
            options={'HIDDEN'},
            maxlen=255,  # Max internal buffer length, longer would be clamped.
            )

    files: CollectionProperty(
            name="File Path",
            type=bpy.types.OperatorFileListElement,
            )

    rename_bones: BoolProperty(
            name="Rename Bones",
            description="Renames Bones/Vertex Groups to real names if they are known",
            default=False,
            )

    merge_meshes: BoolProperty(
            name="Combine Meshes",
            description="Combine all parts of a model into one mesh.\nMay increase performace on large maps",
            default=False,
            )

    use_import_materials: BoolProperty(
            name="Import Textures",
            description="Imports textures and tries to apply them to the models.\nTextures folder must be in the same place as the .cfg you are importing",
            default=True,
            )

    import_material_cbuffers: BoolProperty(
            name="Import Material CBuffers",
            description="Import material CBuffers along with tfx expressions.",
            default=False,
            )
    
    import_lights: BoolProperty(
            name="Import Lights",
            description="Imports lights.\nSome light colors and intensities can/will be wrong",
            default=True,
            )

    import_animations: BoolProperty(
            name="Import Animations",
            description="Imports Animations.\nRequires animations to have been exported with the Entity in Charm.",
            default=False,
            )
    
    light_intensity_override: FloatProperty(
        name="Light Intensity",
        description="Imported light intensity",
        default=10.0,  # Default value
        min=0.0,      # Minimum value
        soft_max=1000.0,  # Maximum value
    )

    override_light_color: BoolProperty(
            name="Override empty light color",
            description="Converts all lights with no color to full white",
            default=False,
            )
    
    use_terrain_dyemap_output: BoolProperty(
            name="Show Terrain Dyemaps",
            description="Use terrain dyemaps as the main shader output",
            default=False,
            )
    
    import_decal_planes: BoolProperty(
            name="Import Decal Planes",
            description="Import decals as planes, this is will not actually project them on surfaces",
            default=False,
            )

    use_geo_node_instancing: BoolProperty(
            name="Use Geo Node Instancing",
            description="Uses Geometry Nodes for mesh instances (Statics and Decorators)",
            default=False,
            )

    use_collection_instancing: BoolProperty(
            name="Use Collection Instancing",
            description="Places map meshes as collection instances using empties.\nMay be slighty faster to import and lighter in the viewport, use Make Instances Real to edit a single object.",
            default=False,
            )

    debug_logs: BoolProperty(
            name="Debug Logs",
            description="Print debug logs to the console",
            default=False,
            )

    def draw(self, context):
        layout = self.layout

        if update_available:
            update_box = layout.box()
            update_box.label(text="Update available: " + latest_version)
            update_box.operator("wm.url_open", text="Get Latest Release").url = "https://github.com/DeltaDesigns/d2-map-importer-addon/releases/latest"

        box = layout.box()
        box.label(text="Current Version: " + current_version)
        box.label(text="Options:")
        box.prop(self, 'rename_bones')
        box.prop(self, 'merge_meshes')
        box.prop(self, 'use_import_materials')
        row = box.row()
        row.enabled = self.use_import_materials
        row.prop(self, 'import_material_cbuffers')
        box.prop(self, 'import_animations')
        box.prop(self, 'import_lights')
        box.prop(self, 'light_intensity_override')
        box.prop(self, 'override_light_color')
        box.prop(self, 'use_geo_node_instancing')
        box.prop(self, 'use_collection_instancing')

        box2 = layout.box()
        box2.label(text="Misc:")
        box2.prop(self, 'use_terrain_dyemap_output')
        box2.prop(self, 'import_decal_planes')
        box2.prop(self, 'debug_logs')
        
    def execute(self, context):
        global Cfg, Game, Name, Type, ExportType, FilePath, AssetsPath, ImportCollection, print_debug_logs, ImportMaterialCBuffers
        Cfg = None
        ImportCollection = None
        FilePath = None
        AssetsPath = None
        Name = None
        Type = "Statics"
        ExportType = "Map"
        print_debug_logs = self.debug_logs
        ImportMaterialCBuffers = self.use_import_materials and self.import_material_cbuffers
        pending_attachments.clear()
        texture_dir_cache.clear()
        processed_materials.clear()
        loaded_cfgs.clear()
        instance_source_collections.clear()
        mesh_uses_left.clear()
        raw_bytecode_materials.clear()
        time_cb0_groups.clear()
        failed_bytecode_materials.clear()

        start_time = time.time()
        # Deselect all objects just in case
        bpy.ops.object.select_all(action='DESELECT')

        if self.files:
            dirname = os.path.dirname(self.filepath)
            FilePath = dirname
            
            file_sizes = [(file, os.path.getsize(os.path.join(dirname, file.name))) for file in self.files]
            # Import Terrain first since it needs its transforms modified outside of instancing, then do biggest to smallest
            sorted_files = sorted(file_sizes, key=lambda x: (0 if "Terrain" in x[0].name else 1, -x[1]))

            # If a map, import every model from every cfg to save as much performance as possible
            skipped_files = prepare_and_process_map(self, sorted_files)

            # This does the actual instancing after everything needed has been imported
            process_instancing(self, sorted_files, skipped_files)

            apply_attachments()

            if self.import_lights:
                add_lights(self)

            if self.import_decal_planes:
                add_decal_planes(self)

            Helpers.log("Removing Temp collection")
            hash_import_list.clear()
            collection = bpy.data.collections.get("Import_Temp")
            if collection:
                # for obj in collection.objects:
                #     bpy.data.objects.remove(obj, do_unlink=True)
                bpy.data.collections.remove(collection, do_unlink=True)

            add_time_modifiers()

            # The final cleanup, purging orphans walks all of bpy.data so it only runs once here
            cleanup()

        end_time = time.time()
        elapsed_seconds = end_time - start_time

        minutes = int(elapsed_seconds // 60)
        seconds = int(elapsed_seconds % 60)
        Helpers.log(f"Import finished in {minutes} minutes and {seconds} seconds")
        if raw_bytecode_materials:
            Helpers.log(f"{len(raw_bytecode_materials)} materials have raw bytecode from an older version of Charm, using 0 for bytecode assigned slots instead.")
        if failed_bytecode_materials:
            Helpers.log(f"{len(failed_bytecode_materials)} materials have bytecode outputs that couldn't be built, using 0 instead.")
        return {'FINISHED'}

# Import everything model needed first for performance reasons, if importing a map
hash_import_list = set()
def PrepareMapImport(self, file):
    Helpers.log(f"Starting import on {ExportType} {Type}: {Name}")

    if Cfg["ExportType"] == "Map":
        if Game == TigerGame.MARATHON:
            Helpers.log("!!!!Importing a Marathon map can take a VERY VERY LONG TIME!!!!")

        collection = bpy.data.collections.get("Import_Temp")
        if not collection:
            bpy.data.collections.new("Import_Temp")
            bpy.context.scene.collection.children.link(bpy.data.collections["Import_Temp"])

        bpy.context.view_layer.active_layer_collection = bpy.context.view_layer.layer_collection.children["Import_Temp"]

        # Newer Charm exports can put every static of the map in one fbx, much faster than an import per mesh
        combined = Cfg.get("CombinedFbx") == True
        if combined:
            ImportCombinedFBX(self, os.path.join(f'{AssetsPath}', f"Models/{Type}/{Cfg['MeshName']}.fbx"))

        # Import FBX files for all meshes
        i = 1
        total = len(Cfg["Instances"])
        for mesh, instances in Cfg["Instances"].items():
            if mesh not in Cfg["Parts"]:
                Helpers.log(f'Mesh {mesh} not in Cfg ({Cfg["MeshName"]}) parts, this shouldnt happen!')
                continue

            # counted for every cfg, DoImport counts it back down while instancing
            mesh_uses_left[mesh] = mesh_uses_left.get(mesh, 0) + 1

            Helpers.log_debug(f'{i}/{total}')
            i+=1
            if mesh in hash_import_list:
                Helpers.log_debug(f'Mesh {mesh} already in hash_import_list (scene), skipping')
                continue
            
            hash_import_list.add(mesh)

            if combined:
                continue # already imported with the rest of the map
            
            if Cfg["Type"] != "Terrain":
                if not ImportFBX(self, os.path.join(f'{AssetsPath}', f"Models/{Type}/{mesh}.fbx")):
                    continue
            else:
                files = glob.glob(os.path.join(f'{AssetsPath}', f"Models/{Type}/{mesh}*.fbx"))
                for file in files:
                    if not ImportFBX(self, file):
                        continue

        if self.merge_meshes:
            CombineMeshes()

# Where all the fun happens..
def DoImport(self):
    # Merge meshes/create instances for maps only
    if Is_Map(ExportType):
        screen = bpy.context.screen
        area = next((area for area in screen.areas if area.type == 'VIEW_3D'), None) if screen else None
        if area: # no 3D View when running in the background
            space = area.spaces.active
            space.clip_start = 0.1
            space.clip_end = 1000000.0

        # Make a collection with the name of the imported fbx for the objects
        collection = bpy.data.collections.get(str(Name))
        if collection is None:
            collection = bpy.data.collections.new(str(Name))
            bpy.context.scene.collection.children.link(collection)
        elif collection.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(collection)
        bpy.context.view_layer.active_layer_collection = FindLayerCollection(bpy.context.view_layer.layer_collection, collection)

        # Loop through and instance meshes
        for mesh, instances in Cfg["Instances"].items():
            if mesh not in Cfg["Parts"]:
                continue

            # Instance the meshes with the necessary transformations
            Helpers.log_debug(f'Instancing {mesh}')
            instance_mesh(self, mesh, instances)

    else:
        # Make a collection with the name of the imported fbx for the objects
        collection = GetImportCollection()
        if collection is None:
            Helpers.log(f"Collection {str(Name)} already exists, skipping...")
            return

        bpy.context.view_layer.active_layer_collection = FindLayerCollection(bpy.context.view_layer.layer_collection, collection)

        # Import single FBX if not a map
        mesh_file = os.path.join(f'{AssetsPath}', f'{Cfg["MeshName"]}.fbx')
        if not ImportFBX(self, mesh_file, force_animations=Is_Cinematic(Type)): # the animations are the whole point of a cinematic
            return
        
        if Game == TigerGame.MARATHON:
            for obj in GetCfgParts():
                store_vertex_positions_attribute(obj)
                store_split_normals_attribute(obj)

        if Game == TigerGame.MARATHON and "Weapon" in Type:
            import_marathon_weapon()
        else:
            # Apply transforms if API type
            if Is_Gear(Type) or Is_Anim(Type):
                # one apply for all parts, on top of whatever the fbx import left selected (its armatures)
                parts = GetCfgParts()
                for obj in parts:
                    obj.select_set(True)
                if parts:
                    bpy.ops.object.transform_apply()

            # object transform offsets, the actors of a cinematic are placed by their animation
            for name, mesh in ([] if Is_Cinematic(Type) else globals.Cfg["Parts"].items()):
                if "TranslationOffset" in mesh:
                    location = mesh["TranslationOffset"]
                    rot = mesh["RotationOffset"]
                    quat = mathutils.Quaternion([rot[3], rot[0], rot[1], rot[2]])
                    scale = mathutils.Vector([mesh.get("ScaleOffset", 1.0)] * 3)

                    for obj in GetCfgParts():
                        armature = obj.find_armature()
                        if armature:
                            armature.location += mathutils.Vector(location)
                            armature.rotation_mode = 'QUATERNION'
                            armature.rotation_quaternion = quat @ obj.rotation_quaternion
                            armature.scale = scale
                            break

                        obj.location += mathutils.Vector(location)
                        obj.rotation_mode = 'QUATERNION'
                        obj.rotation_quaternion = quat @ obj.rotation_quaternion
                        obj.scale = scale

            # Entity children that follow a bone on their parent, attached once everything is imported
            if "Parent" in Cfg:
                queue_attachment()


    # Assign materials if enabled
    if self.use_import_materials:
        assign_materials()
        if Is_Gear(Type):
            assign_gear_shader()

    # a cinematic has an armature for every actor, fix_dupe_bones would merge them all into the first one, setup_cinematic renames them instead
    if (self.rename_bones or Is_Gear(Type) or Is_Anim(Type)) and not Is_Cinematic(Type):
        fix_dupe_bones()

    if self.import_animations and not Is_Map(Type):
        parts = GetCfgParts()
        main_armature = parts[0].find_armature() if parts else None
        if main_armature is not None:
            import_animation_files(main_armature, Cfg["MeshName"])

    # Weapons also have their first person rig and its animations
    if Is_Gear(Type) and self.import_animations:
        import_first_person_rig(self)

    if Is_Cinematic(Type):
        setup_cinematic(self)

    # Add terrain dyemaps if applicable
    if "Terrain" in Type and "TerrainDyemaps" in Cfg:
        add_terrain_dyemaps(self)

#--------------------------------------------------------------------#    
icons_dir = os.path.join(os.path.dirname(__file__), "icons")
custom_icon_col = {}

# Update variables
update_available = False
patch_notes = ""
latest_version = ""
current_version = '.'.join(map(str, bl_info["version"])) # set up front, the dialog draws it even when the update check fails

# Runs on a background thread so a slow or missing connection doesn't hold up Blender's startup
def check_for_updates():
    global latest_version
    global patch_notes
    global update_available

    repo_name = 'DeltaDesigns/d2-map-importer-addon'
    api_url = f'https://api.github.com/repos/{repo_name}/releases/latest'
    headers = {'Accept': 'application/vnd.github.v3+json'}

    try:
        response = requests.get(api_url, headers=headers, timeout=5)
        response.raise_for_status()
        data = json.loads(response.text)
        latest = data['tag_name'].replace("v", "")
        latest_tuple = tuple(int(x) for x in latest.split("."))
    except Exception:
        # something went wrong with the API request or the tag isn't a version, just skip the check
        return

    latest_version = latest
    patch_notes = data['body']
    # compare as tuples, (1, 10, 0) > (1, 9, 0)
    update_available = latest_tuple > tuple(bl_info["version"])

def menu_func_import(self, context):
    self.layout.operator(ImportDestinyCfg.bl_idname, text="Tiger Importer (.cfg)", icon_value=custom_icon_col["import"]['D2ICON'].icon_id)

def register_importer():
    import bpy.utils.previews
    
    custom_icon = bpy.utils.previews.new()
    custom_icon.load("D2ICON", os.path.join(icons_dir, "destiny_icon.png"), 'IMAGE')
    custom_icon_col["import"] = custom_icon

    bpy.utils.register_class(ImportDestinyCfg)
    bpy.types.TOPBAR_MT_file_import.append(menu_func_import)

    # 4.2+ has an "Allow Online Access" preference add-ons should respect, older versions have no such setting
    if getattr(bpy.app, "online_access", True):
        threading.Thread(target=check_for_updates, daemon=True).start()

def unregister_importer():
    bpy.utils.previews.remove(custom_icon_col["import"])
    bpy.utils.unregister_class(ImportDestinyCfg)
    bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)

if __name__ == "__main__":
    register_importer()

    # test call
    bpy.ops.destiny.importer('INVOKE_DEFAULT')
