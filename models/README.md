# models

本地模型缓存目录（默认路径由 `AI_VIDEOS_FACE_DETECTOR_MODEL_PATH` 配置）。

- `face_detection_yunet_2023mar.onnx`：OpenCV Zoo 的 YuNet 人脸检测模型（ONNX，约 230 KB），用于**肖像打码**。
  来源：<https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet>
  （OpenCV Zoo 采用 Apache-2.0；YuNet 模型 MIT）。

重新下载：

```bash
curl -L -o models/face_detection_yunet_2023mar.onnx \
  "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
```
