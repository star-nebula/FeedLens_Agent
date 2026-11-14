@echo off
REM FeedLens 一键验证入口（Windows）。参数原样转发给 scripts\verify.py，退出码透传。
REM   verify.cmd            全量
REM   verify.cmd --fast     只跑真实数据流
REM   verify.cmd -v         展开输出
setlocal
pushd "%~dp0"
python "%~dp0scripts\verify.py" %*
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
