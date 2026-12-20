FROM ubuntu:22.04

# 国内构建默认使用阿里云镜像；如在海外构建，可改回 archive.ubuntu.com / pypi.org
ARG APT_MIRROR=mirrors.aliyun.com
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

ENV TZ=Asia/Shanghai
ENV DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

# 单一 Python 服务：不再需要 lighttpd / supervisord / schedule
RUN sed -i \
        -e "s|http[s]*://archive.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" \
        -e "s|http[s]*://security.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" \
        -e "s|http[s]*://ports.ubuntu.com/ubuntu-ports|http://${APT_MIRROR}/ubuntu-ports|g" \
        /etc/apt/sources.list \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y \
        python3 python3-pip tzdata ca-certificates \
    && pip3 install --no-cache-dir -i "${PIP_INDEX_URL}" \
        python-dotenv requests \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo "Asia/Shanghai" > /etc/timezone

WORKDIR /app

# 新前端静态资源（观看 / 订阅 / 设置），由 server.py 提供 /ui/* 与 /
COPY web/ /app/www/
ENV HEIPTV_UI_DIR=/app/www
ENV HEIPTV_LOG_DIR=/app/logs

RUN mkdir -p /app/logs /app/config /app/output/lighttpd/root

EXPOSE 18123

CMD ["python3", "/app/config/server.py"]
