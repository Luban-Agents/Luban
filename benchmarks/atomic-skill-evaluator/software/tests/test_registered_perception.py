import numpy as np
import pytest
from atomic_skill_backends.registered_perception_backend import components,decode_depth

def test_separated_instances_keep_geometry_and_color():
    rgb=np.zeros((40,40,3),dtype=np.uint8)
    rgb[3:9,4:12,0]=220;rgb[20:28,22:29,0]=200;rgb[12:18,14:21,1]=190
    found=components(rgb)
    assert len(found)==3
    assert sorted(x['bbox_xyxy'] for x,m in found)==[[4,3,12,9],[14,12,21,18],[22,20,29,28]]
    assert sum(m.sum() for x,m in found)==48+56+42

def test_depth_buffer_metric_transform_and_invalid_pixels():
    near,far=.05,3.
    metric=np.array([[.2,.7],[2.,1.]])
    buffer=(far-near*far/metric)/(far-near)
    decoded,valid=decode_depth(buffer,near,far,[.1,3])
    assert np.allclose(decoded,metric)
    assert valid.all()
    decoded,valid=decode_depth(np.array([[1.,np.nan,-.1]]),near,far,[.1,3])
    assert not valid.any()
    assert np.isnan(decoded).all()

def test_invalid_camera_range_is_rejected():
    with pytest.raises(ValueError):decode_depth(np.zeros((2,2)),1,.5,[.1,3])
