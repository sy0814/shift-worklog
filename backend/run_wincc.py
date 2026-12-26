"""Windows 服务直接用基础 Python 启动，和网页共用虚拟环境。"""

from run_server import use_venv

if __name__ == "__main__":
    use_venv()
    from app.wincc.receiver import main

    main()
