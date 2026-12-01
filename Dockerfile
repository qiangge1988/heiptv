FROM ubuntu:22.04

# 国内构建默认使用阿里云镜像；如在海外构建，可改回 archive.ubuntu.com / pypi.org
ARG APT_MIRROR=mirrors.aliyun.com
ARG PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple/

ENV TZ=Asia/Shanghai
ENV DEBIAN_FRONTEND=noninteractive

# 安装系统依赖
RUN sed -i \
        -e "s|http[s]*://archive.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" \
        -e "s|http[s]*://security.ubuntu.com/ubuntu|http://${APT_MIRROR}/ubuntu|g" \
        -e "s|http[s]*://ports.ubuntu.com/ubuntu-ports|http://${APT_MIRROR}/ubuntu-ports|g" \
        /etc/apt/sources.list \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get install -y \
        python3 python3-pip lighttpd supervisor curl tzdata \
    && pip3 install --no-cache-dir -i "${PIP_INDEX_URL}" \
        python-dotenv requests schedule \
    && rm -rf /var/lib/apt/lists/* \
    && ln -sf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime \
    && echo "Asia/Shanghai" > /etc/timezone

# 复制 supervisord 配置
COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# 复制 lighttpd 配置
COPY lighttpd.conf /etc/lighttpd/lighttpd.conf

WORKDIR /app

EXPOSE 8080 554

CMD ["/usr/bin/supervisord", "-c", "/etc/supervisor/conf.d/supervisord.conf"]
