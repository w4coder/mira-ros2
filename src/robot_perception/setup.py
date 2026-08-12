from setuptools import find_packages, setup

package_name = 'robot_perception'

setup(
    name=package_name,
    version='0.0.1',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='prince',
    maintainer_email='nickscorp.tech@gmail.com',
    description='Perception nodes (audio + vision) for the robot OS project',
    license='Apache-2.0',
    python_requires='>=3.10',
    entry_points={
        'console_scripts': [
            'vision_node = robot_perception.vision_node:main',
            'audio_node = robot_perception.audio_node:main',
            'stt_node = robot_perception.stt_node:main',
            'diarization_node = robot_perception.diarization_node:main',
            'attention_node = robot_perception.attention_node:main',
            'orchestrator_node = robot_perception.orchestrator_node:main',
            'cognition_node = robot_perception.cognition_node:main',
            'tts_node = robot_perception.tts_node:main',
            'expression_controller_node = robot_perception.expression_controller_node:main',
            'ui_bridge_node = robot_perception.ui_bridge_node:main',
            'memory_node = robot_perception.memory_node:main',
        ],
    },
)
