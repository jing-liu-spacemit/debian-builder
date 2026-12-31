# 复用官方依赖列表和生成器，但不进入为自动构建设置的故意失败目标。
.PHONY: ci-prepare-control
ci-prepare-control: debian/bin/gencontrol.py $(CONTROL_FILES)
	PYTHONHASHSEED=0 $<
	md5sum $^ > debian/control.md5sum
