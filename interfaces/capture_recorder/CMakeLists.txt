cmake_minimum_required(VERSION 3.16)
project(capture_recorder)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(builtin_interfaces REQUIRED)

# Keep the ROS package name identical to the recorder's wire types.
rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/RecordingStatus.msg"
  "msg/VideoPacket.msg"
  "msg/VectorSample.msg"
  "srv/StartRecording.srv"
  "srv/StopRecording.srv"
  DEPENDENCIES builtin_interfaces)

set(CAPTURE_ROS_SETUP "/opt/ros/humble/setup.bash" CACHE FILEPATH "ROS underlay setup")
configure_file(setup.bash.in capture_setup.bash @ONLY)
install(FILES "${CMAKE_CURRENT_BINARY_DIR}/capture_setup.bash" DESTINATION . RENAME setup.bash)
ament_export_dependencies(rosidl_default_runtime)
ament_package()
