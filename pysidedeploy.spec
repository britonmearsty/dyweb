[app]
title = dyweb
project_dir = .
input_file = main.py
exec_directory = .
project_file = 
icon = resources/logo.png

[python]
packages = Nuitka==4.1.1
android_packages = buildozer==1.6.0,cython==0.29.33

[qt]
qml_files = 
excluded_qml_plugins = 
modules = Core,DBus,Gui,Network,OpenGL,Positioning,PrintSupport,Qml,QmlMeta,QmlModels,QmlWorkerScript,Quick,QuickWidgets,WebChannel,WebEngineCore,WebEngineWidgets,Widgets
plugins = accessiblebridge,egldeviceintegrations,generic,iconengines,imageformats,networkaccess,networkinformation,platforminputcontexts,platforms,platforms/darwin,platformthemes,position,printsupport,qmltooling,scenegraph,styles,tls,vectorimageformats,wayland-decoration-client,wayland-graphics-integration-client,wayland-shell-integration,xcbglintegrations

[android]
wheel_pyside = 
wheel_shiboken = 
plugins = 

[ios]
wheel_pyside = 
wheel_shiboken = 
xcframework_path = 
bundle_id = 
team_id = 
version = 0.1.0
deployment_target = 
entitlements = 
signing_style = Automatic
header_search_paths = 

[nuitka]
macos.permissions = 
mode = standalone
extra_args = --quiet --noinclude-qt-translations --include-data-dir=config=config --include-data-dir=resources=resources --include-data-dir=.venv/lib/python3.14/site-packages/PySide6/Qt/translations/qtwebengine_locales=qtwebengine_locales

[buildozer]
mode = debug
recipe_dir = 
sdk_path = 
ndk_path = 
local_libs = 
arch = 

