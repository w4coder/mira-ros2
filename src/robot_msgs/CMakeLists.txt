cmake_minimum_required(VERSION 3.8)
project(robot_msgs)

find_package(ament_cmake REQUIRED)
find_package(rosidl_default_generators REQUIRED)
find_package(std_msgs REQUIRED)
find_package(action_msgs REQUIRED)

rosidl_generate_interfaces(${PROJECT_NAME}
  "msg/Transcript.msg"
  "msg/SpeakerSegment.msg"
  "msg/SpeakerSegmentArray.msg"
  "msg/Intent.msg"
  "msg/FaceExpression.msg"
  "msg/TaskStatus.msg"
  "msg/SchedulerState.msg"
  "srv/MemoryQuery.srv"
  "srv/MemoryWrite.srv"
  "srv/MemoryForget.srv"
  "srv/MemoryBrowse.srv"
  "srv/MemoryDelete.srv"
  "srv/ConversationQuery.srv"
  "srv/ConversationRotate.srv"
  "action/Speak.action"
  "action/Generate.action"
  "action/ExecuteBackground.action"
  DEPENDENCIES std_msgs action_msgs
)

ament_package()
